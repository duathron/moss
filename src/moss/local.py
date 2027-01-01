"""The small model on this device (part W11-2, docs/pi.md): moss asks it over a Unix socket, and nothing leaves for it.

It does two things. Behind the word lists it says whether a text has to stay here, because it is about health or about
who looks after a child: a yes keeps the text away from Claude, a no changes nothing. It does not say which of the two
it is, so nobody is told that it is health: only the word lists know that. And it reads a message that Claude does not
read. It never frees what the lists hold back, never saves anything and never answers a yes or no of moss.

One question for each connection, one line of JSON there and back; the caller sets the limit and closes. Without the
service, or if it is too slow, the word lists alone decide, as before.

What it has said of a text stays in memory only, and no text and no verdict is logged, stored or in a `repr`. A yes for
a plan, a fact or a list is stored with it by whoever stores it, as the mark that it stays here (`memory.Entry.health`).
All of this belongs to the one thread that answers messages.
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
PIECE: Final = 400  # characters: a longer text is asked about in pieces of about this size
LONGEST: Final = 30.0  # nobody waits longer than that for one message, then the word lists alone decide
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

Lost = str  # why there is no answer: "absent", "starting", "stopped", "late", "other" or "failed"


def _key(text: str) -> str:
    """The words of a text, each between two spaces: `a in b` then compares whole words."""
    words = re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())
    return f" {' '.join(words)} " if words else ""


def _time_for(text: str) -> float:
    """How long the answer about this text may take."""
    ends = len(re.findall(r"[.!?]\s|\n", text.strip()))
    return min(HEALTH + FURTHER * (min(ends, len(text) // SHORT) + len(text) // LONG), LONGEST)


def _pieces(text: str) -> list[str]:
    """Whole sentences together, as many as `PIECE` holds: the service judges them one by one anyway."""
    pieces = [""]
    for sentence in re.split(r"(?<=[.!?]\s)|(?<=\n)", text):
        if pieces[-1] and len(pieces[-1]) + len(sentence) > PIECE:
            pieces.append("")
        pieces[-1] += sentence
    return pieces


def _remember[T](kept: dict[str, T], key: str, value: T) -> None:
    kept[key] = value
    if len(kept) > MOST:
        del kept[next(iter(kept))]


class Model:
    """`path` None: there is no such model. `clock` is a monotonic clock."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = monotonic) -> None:
        self._path, self._clock = path, clock
        self._yes: dict[str, None] = {}
        self._no: dict[str, None] = {}
        self._unheard: dict[str, bool] = {}  # no answer came; whether somebody has waited for it
        self._waiting: dict[str, str] = {}  # texts for `idle`, by their key
        self._begun = self._heard = clock()  # when it has answered last
        self._fails, self._last_fail, self._idle_from = 0, 0.0, 0.0
        self._spent = 0.0  # so long somebody has waited since `begin`
        self._is_gone = False  # there is a socket, but nobody behind it
        self._loading: float | None = None  # since when it says that it is loading

    # ---- what stays here ----

    def hold(self, texts: Iterable[str]) -> None:
        """These are marked where they are stored: that counts here as its own yes, also without a model."""
        for text in texts:
            if key := _key(text):
                self._learn(key, True)

    def begin(self) -> None:
        """A new message, or a new step of moss's own work: whoever waits for it waits `LONGEST` at most."""
        self._spent = 0.0

    def is_yes(self, text: str) -> bool:
        """Does the model say that this very text has to stay here? Asked on the spot if it is not known."""
        known = self._verdict(_key(text))
        return (self._look(text) if known is None else known) is True

    def stays(self, text: str) -> bool:
        """Must this stay here? Without an answer it must if it is a part of something held back, or the other way
        round. A mark is not stored for that: see `is_yes`."""
        return self.is_yes(text) or self.holds(text)

    def any_stays(self, texts: Iterable[str]) -> bool:
        """Must one of these texts, which stand on their own, stay here? One question for all that are new, and only if
        that is a yes one for each of them, up to the first yes."""
        new = []
        for text in dict.fromkeys(texts):
            known = self._verdict(_key(text))
            if known:
                return True
            if known is None:
                new.append(text)
        whole = "\n".join(new)
        if len(new) > 1 and not self.is_yes(whole):
            return self._verdict(_key(whole)) is None and any(self._is_near(_key(text)) for text in new)
        return any(map(self.stays, new))

    def which_stay(self, texts: Iterable[str]) -> frozenset[str]:
        """Those of these texts that must stay here, as `stays` says of each. What is new is asked about together, the
        first text first, and only if that is a yes each one alone: so they share the time that one message has."""
        texts = tuple(dict.fromkeys(texts))
        new = [text for text in texts if self._verdict(_key(text)) is None]
        whole = "\n".join(new)
        if len(new) > 1 and not self.is_yes(whole):
            return frozenset(text for text in texts if self._has_to_stay(_key(text)))
        return frozenset(text for text in texts if self.stays(text))

    def _has_to_stay(self, key: str) -> bool:
        known = self._verdict(key)
        return self._is_near(key) if known is None else known

    def tells(self, text: str) -> bool:
        """Does a text of moss name something that has to stay here, as a list does with the title of an appointment?
        One word alone counts only in quotation marks: a name must not hold back all that has it in it."""
        key = _key(text)
        quoted = [(_key(one), one.endswith("…")) for one in re.findall(r"„([^“]+)“", text)]
        return any(
            (len(held.split()) > 1 and held in key)
            or any(held == one or (is_cut and one.strip() and held.startswith(one.rstrip())) for one, is_cut in quoted)
            for held in self._yes
        )

    def holds(self, text: str) -> bool:
        """As `stays`, but without a question: what nobody has asked about is not held."""
        key = _key(text)
        known = self._verdict(key)
        return known is True or (known is None and key in self._unheard and self._is_near(key))

    def said_yes(self, text: str) -> bool:
        """Has the model said so of this very text?"""
        return self._verdict(_key(text)) is True

    def is_unsaid(self, text: str) -> bool:
        """There is such a model, but it has said nothing about this very text: it is loading, or does not answer."""
        return self._path is not None and self._path.parent.is_dir() and self._verdict(_key(text)) is None

    def may_go(self, *texts: str) -> bool:
        """May these go along beside something else? While there is a model only what it has seen; it sees the rest
        later."""
        known = {text: self._verdict(_key(text)) for text in texts}
        if any(known.values()):
            return False
        new = [text for text, verdict in known.items() if verdict is None]
        if new and self._is_there():
            self.see_later(new)
            return False
        return not any(self._is_near(_key(text)) for text in new)

    def see_next(self, texts: Iterable[str]) -> None:
        """As `see_later`, but before all that waits already: the next message may need it."""
        before, self._waiting = self._waiting, {}
        self.see_later(texts)
        self._waiting |= {key: text for key, text in before.items() if key not in self._waiting}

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
            self.is_yes(text)

    def idle(self, stop: Callable[[], bool]) -> None:
        """One text that waits, while nobody else does: `stop` ends it."""
        while self._waiting and self._clock() >= self._idle_from:
            key, text = next(iter(self._waiting.items()))
            if self._verdict(key) is not None:
                del self._waiting[key]
                continue
            if self._look(text, stop) in ("failed", "other"):  # behind all the others, and not at once
                self._idle_from = self._clock() + BACK_OFF
                self._waiting[key] = self._waiting.pop(key)
            return

    def has_waiting(self) -> bool:
        return bool(self._waiting)

    def _verdict(self, key: str) -> bool | None:
        """A yes counts for the very same text, a no for every part of it too. None: nobody has said anything yet."""
        if key in self._yes:
            return True
        return False if key in self._no or any(key in seen for seen in self._no) or not key else None

    def _is_near(self, key: str) -> bool:
        """Is it a part of something held back, or the other way round? Only this decides if no answer comes."""
        return any(key in held or held in key for held in self._yes)

    def _look(self, text: str, stop: Callable[[], bool] | None = None) -> bool | Lost:
        """Ask piece by piece: a yes counts at once, and a second try begins where the first has ended. If somebody has
        waited for this text in vain, the second try is short."""
        key = _key(text)
        end = self._spent + (HEALTH if self._unheard.get(key) else LONGEST)
        for piece in _pieces(text):
            known = self._verdict(_key(piece))
            if known is None:
                question = {"was": "gesundheit", "text": piece}
                answer = self._ask(question, _time_for(piece), stop, LONGEST if stop else end - self._spent)
                if not isinstance(answer, dict):
                    if stop is None:
                        _remember(self._unheard, key, answer == "failed")
                    return answer
                known = self._learn(_key(piece), answer["ja"])
            if known:
                return self._learn(key, True)
        return self._learn(key, False)

    def _learn(self, key: str, is_yes: bool) -> bool:
        _remember(self._yes if is_yes else self._no, key, None)
        self._waiting.pop(key, None)
        self._unheard.pop(key, None)
        return is_yes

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
        if self._is_gone or self._fails >= FAILS or not self.is_set_up():
            return False
        return self._loading is None or self._clock() < self._loading + STARTING

    def _is_paused(self) -> bool:
        return self._fails >= FAILS and self._clock() < self._last_fail + PAUSE

    # ---- the line ----

    def _ask(
        self,
        question: dict[str, str],
        limit: float,
        stop: Callable[[], bool] | None = None,
        within: float = LONGEST,
    ) -> dict[str, Any] | Lost:
        """The checked answer, or why there is none. With `stop` it is work in the background: then a lost answer says
        nothing about the pause, a long text of the calendar must not switch off the guard for messages. Nor does one
        that had less than its `limit`, because only `within` was left."""
        if not self.is_set_up() or (question["was"] != "bereit" and self._is_paused()):
            return "absent"
        is_waited_for = stop is None and question["was"] != "bereit"
        left = min(within, LONGEST - self._spent) if is_waited_for else limit
        if left <= 0:
            return "late"
        self._is_gone = False
        begun = self._clock()
        try:
            answer = _checked(question["was"], self._exchange(question, min(limit, left), stop))
        except FileNotFoundError, ConnectionRefusedError, PermissionError:
            self._is_gone = True
            return "absent"
        except InterruptedError:
            return "stopped"
        except Exception:
            answer = "failed"
        if is_waited_for:
            self._spent += self._clock() - begun
        if isinstance(answer, dict):
            self._loading, self._heard = None, self._clock()
            self._fails = self._fails if question["was"] == "bereit" else 0
        elif answer == "starting":
            self._loading = self._clock() if self._loading is None else self._loading
        elif answer == "failed" and is_waited_for and limit <= left:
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
