"""The small language model of moss, a service of its own on the Pi (docs/pi.md, "The small model").

model.py SOCKET MODEL CACHE PACKAGE: a socket in the file system, the model file, a folder for the weights as the
package prepares them, and the folder with the unpacked package `litert_lm`. Only this program uses that package. It
runs behind the wall, without any network (units/moss-model.service).

One question for each connection: one line of JSON, at most 32 KB, answered by one line, then closed.

    {"was": "gesundheit", "text": "…"}                    {"ja": true} or {"ja": false}
    {"was": "verstehen", "text": "…", "heute": "Mittwoch, 30.12.2026"}      {"antwort": "<the JSON the model wrote>"}
    {"was": "bereit"}                                     {"bereit": true}
    {"was": "version"}                                    {"version": "<another one if it could answer otherwise>"}
    everything else                                       {"fehler": "startet" | "frage" | "zu lang" | "modell"}

`startet`: the model is still loading. `frage`: this is no question of the list above. `zu lang`: over 32 KB, or a text
over 400 characters that is to be understood. `modell`: the model has failed at this question.

Questions are answered one after the other. If the caller closes the connection, the work on his question ends as
soon as the model lets go. If it never does, the service ends itself, and systemd starts it again. No text and no answer
is printed, written or kept: each question gets a copy of a conversation that knows only its instruction, and that copy
is thrown away after it.
"""

import hashlib
import json
import os
import re
import select
import socket
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path

from moss.prompts import gesundheit, verstehen

LINE = 32 * 1024  # bytes of a question
PATIENCE = 2.0  # seconds for a caller to send his line
GONE = 60.0  # seconds after a caller has left: work that has not ended by then never will
LOADING = 15 * 60.0  # seconds. The first start takes some minutes, for the weights are prepared
CONTEXT = 2560  # tokens of one conversation: instruction, question and answer
ANSWER = 160  # tokens
ROOM = 400  # tokens that must be free for one more sentence
SHORT = 25  # characters: what is shorter is judged together with the sentence after it
LONG = 200
WHOLE = 400  # characters that are understood at once: the answer repeats them, and a longer one would be cut off
FIRST = "Wie bediene ich dich?"  # with it each instruction is read once
# The package keeps what the first copy of a conversation was asked, and fails when a later copy is asked exactly that
# (0.21.0, seen on 30 December 2026). So the first one is not a text of the family but this, which nobody writes.
SECOND = "Siebzehn blaue Regenschirme zählen rückwärts bis zum Aufwärmen."


def pieces(text: str) -> list[str]:
    """A long text sentence by sentence, and nothing of it left out. In a longer piece the model overlooks one that
    says something about health between harmless ones (measured 30 December 2026)."""
    found = [""]
    for part in re.findall(r".+?(?:[.!?]+\s+|\n\s*|$)", text.strip(), re.DOTALL):
        while len(part) > LONG:  # no end of a sentence in sight: cut between two words
            cut = part.rfind(" ", 1, LONG) + 1 or LONG
            found.append(part[:cut])
            part = part[cut:]
        if len(found[-1]) >= SHORT:
            found.append("")
        found[-1] += part
    return [one.strip() for one in found if one.strip()]


class Model:
    """The package, for the two tasks. Every method but `cancel` belongs to one and the same thread."""

    def __init__(self, model: str, cache: str) -> None:
        self.files = model, cache
        self.version = ""
        self.read: dict[str, object] = {}  # one conversation for each task that has read its instruction
        self.ready: dict[str, object] = {}  # and a copy of it for the next question
        self.engine = None
        self.lock = threading.Lock()
        self.talk = None  # the conversation at work
        self.is_cancelled = False

    def load(self) -> None:
        import litert_lm as package

        package.set_min_log_severity(package.LogSeverity.SILENT)  # its own lines could hold a text
        model, cache = self.files
        self.version = version(Path(model), Path(package.__file__).parent)
        cpu = package.interfaces.CPU(thread_count=4)
        self.engine = package.Engine(model, backend=cpu, max_num_tokens=CONTEXT, cache_dir=cache)
        guided = package.LiteRtLmConstraintProviderType.LL_GUIDANCE
        self.tasks = {
            "gesundheit": (gesundheit.SYSTEM, package.ResponseFormat.regex("(ja|nein)")),
            "verstehen": (verstehen.SYSTEM, package.ResponseFormat.json(verstehen.SCHEMA)),
        }
        for task, (system, _) in self.tasks.items():
            self.read[task] = self.engine.create_conversation(
                messages=[{"role": "system", "content": system}],
                thinking_config=package.ThinkingConfig(enable_thinking=False),
                sampler_config=package.SamplerConfig(top_k=1, temperature=0.0, seed=1),
                constrained_decoding_config=package.ConstrainedDecodingConfig(enable=True, provider=guided),
                max_output_tokens=ANSWER,
            )
        for task, ask in (("gesundheit", health), ("verstehen", lambda text: understood(text, "Mittwoch, 30.12.2026"))):
            self._say(task, self.read[task], ask(FIRST))
            with self.read[task].clone() as talk:
                self._say(task, talk, ask(SECOND))
        self.prepare()
        print("Das Modell ist bereit.")

    def prepare(self) -> None:
        """A copy takes longer than an answer, so it is made before somebody waits for it."""
        for task, talk in self.read.items():
            if task not in self.ready:
                self.ready[task] = talk.clone()

    def ask(self, question: dict[str, str]) -> dict[str, object]:
        self.is_cancelled = False
        text = question["text"]
        if question["was"] == "gesundheit":
            return {"ja": self._is_about_health(text)}
        with self._copy("verstehen") as talk:
            return {"antwort": self._say("verstehen", talk, understood(text, question["heute"]))}

    def _is_about_health(self, text: str) -> bool:
        """All sentences in one conversation, for a new copy takes longer than an answer. One yes is enough."""
        waiting = pieces(text)
        while waiting:
            with self._copy("gesundheit") as talk:
                while waiting and talk.token_count < CONTEXT - ROOM:
                    if self._say("gesundheit", talk, health(waiting.pop(0))) == "ja":
                        return True
        return False

    def _copy(self, task: str):
        return self.ready.pop(task, None) or self.read[task].clone()

    def _say(self, task: str, talk, said: str) -> str:
        with self.lock:
            if self.is_cancelled:
                raise InterruptedError
            self.talk = talk
        try:
            answer = talk.send_message(said, response_format=self.tasks[task][1])
        finally:
            with self.lock:
                self.talk = None
        if self.is_cancelled:
            raise InterruptedError
        return "".join(part.get("text", "") for part in answer["content"])

    def cancel(self) -> None:
        """From another thread, again and again until the work has ended: one that comes too early is forgotten."""
        with self.lock:
            self.is_cancelled = True
            if self.talk is not None:
                self.talk.cancel_process()

    def close(self) -> None:
        """The conversations first. With one of them still open the engine crashes at its end."""
        for talk in (*self.ready.values(), *self.read.values()):
            talk.close()
        self.ready, self.read = {}, {}
        if self.engine is not None:
            self.engine.close()


def version(model: Path, package: Path) -> str:
    """What an answer about health depends on: this program, its instruction, the model and the package. `mossd model`
    has compared the checksum of the model, and reading it once more would take too long: its size and time will do."""
    found = hashlib.sha256(Path(__file__).read_bytes())
    found.update(gesundheit.SYSTEM.encode())
    if model.exists():
        found.update(f"{model.name} {model.stat().st_size} {model.stat().st_mtime_ns}".encode())
    found.update(" ".join(sorted(one.name for one in package.parent.glob("litert_lm*"))).encode())
    return found.hexdigest()


def health(text: str) -> str:
    return f"Nachricht: {text}\nAntwort:"


def understood(text: str, today: str) -> str:
    return json.dumps({"Heute": today, "Texte": [text]}, ensure_ascii=False)


def receive(caller: socket.socket) -> bytes:
    """His line. What is over the limit is read and thrown away: with it left there he would not get his answer."""
    line, end = b"", time.monotonic() + PATIENCE
    while b"\n" not in line and (left := end - time.monotonic()) > 0:
        caller.settimeout(left)
        got = caller.recv(LINE)
        line += got[: LINE + 1 - len(line)]
        if not got or b"\n" in got:
            break
    return line


def understand(line: bytes) -> dict[str, str] | None:
    """The question in this line, or None."""
    try:
        question = json.loads(line)
    except ValueError, RecursionError:
        return None
    if not isinstance(question, dict) or not all(isinstance(one, str) for one in question.values()):
        return None
    fields = {
        "bereit": {"was"},
        "version": {"was"},
        "gesundheit": {"was", "text"},
        "verstehen": {"was", "text", "heute"},
    }
    return question if set(question) == fields.get(question.get("was", "")) else None


def is_gone(caller: socket.socket) -> bool:
    waiting = select.poll()
    waiting.register(caller, select.POLLIN)  # with 0 the Mac never says that a connection has ended
    return any(events & select.POLLHUP for _, events in waiting.poll(0))


def give_up() -> None:
    """The package hangs, and a thread cannot be ended from outside. systemd starts this service again."""
    print("Das Modell hängt. Der Dienst endet und beginnt neu.")
    os._exit(1)


def answer(caller: socket.socket, pool: ThreadPoolExecutor, model: Model, loading: Future) -> dict[str, object]:
    line = receive(caller)
    if len(line) > LINE:
        return {"fehler": "zu lang"}
    if (question := understand(line)) is None:
        return {"fehler": "frage"}
    if not loading.done():
        return {"fehler": "startet"}
    if question["was"] == "bereit":
        return {"bereit": True}
    if question["was"] == "version":
        return {"version": model.version}
    if question["was"] == "verstehen" and len(question["text"]) > WHOLE:
        return {"fehler": "zu lang"}
    job, here = pool.submit(model.ask, question), time.monotonic()
    while not job.done():
        if not is_gone(caller):
            here = time.monotonic()
        else:
            model.cancel()
            if time.monotonic() - here > GONE:
                give_up()
        wait([job], 0.05)
    if (problem := job.exception()) is None:
        return job.result()
    if not model.is_cancelled:  # the package has an error of its own for that
        print(f"Eine Frage ist gescheitert: {type(problem).__name__}")  # no more: it could hold the text
    return {"fehler": "modell"}


def serve(listening: socket.socket, model: Model) -> None:
    """Until Ctrl-C, or until the model does not load or can make no copy any more."""
    listening.settimeout(1)
    with ThreadPoolExecutor(1) as pool:
        loading = made = pool.submit(model.load)
        began, was_asked = time.monotonic(), False
        try:
            while True:
                if made.done():
                    made.result()
                    if was_asked:
                        made, was_asked = pool.submit(model.prepare), False
                elif not loading.done() and time.monotonic() - began > LOADING:
                    give_up()
                try:
                    caller, _ = listening.accept()
                except TimeoutError:
                    continue
                with caller:
                    try:
                        said = answer(caller, pool, model, loading)
                        caller.settimeout(PATIENCE)
                        caller.sendall(json.dumps(said).encode() + b"\n")
                    except OSError:
                        pass  # he has gone
                was_asked = True
        finally:
            closing = pool.submit(model.close)
            while not closing.done():
                model.cancel()
                wait([closing], 0.1)


def main(args: list[str]) -> int:
    place, model, cache, package = args
    # The package prints what it stumbles over, and that can be a piece of an answer. From here on only `sys.stdout`
    # leads into the log, and only this program writes to it.
    sys.stdout = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8")
    nothing = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nothing, 1)
    os.dup2(nothing, 2)
    sys.path.append(package)
    Path(place).unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as listening:
        listening.bind(place)
        listening.listen(16)
        print("Das Modell wird geladen.")
        try:
            serve(listening, Model(model, cache))
        except KeyboardInterrupt:
            return 0
        except Exception as problem:
            print(f"Das Modell läuft nicht: {type(problem).__name__}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
