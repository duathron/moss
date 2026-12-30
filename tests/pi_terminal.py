"""A real terminal with a shell in it that writes a history, as after `ssh`: for what a paste leaves behind.
Runs on the Mac (`test_pi_mossd.py`) and in the CI job `pi` (`pi_system.py`)."""

import contextlib
import os
import pty
import select
import signal
import time
from collections.abc import Iterable
from pathlib import Path

PROMPT = "shell> "
ASKED = "Du siehst nichts davon."
KEY = "\n".join(
    ("-----BEGIN PGP PRIVATE KEY BLOCK-----", "", *(f"kunstwort{n:02}" * 5 for n in range(30)))
    + ("-----END PGP PRIVATE KEY BLOCK-----", "")
)
HALF = len(KEY) // 2 + 7  # in the middle of a line
CTRL_C = "\x03"
GONE = "the window is gone"
REST = [KEY[HALF : HALF + 300], 0.4, KEY[HALF + 300 :]]
PASTES = {  # what stands before the command, and what comes when it asks
    "Ctrl-C": ("", [KEY[:HALF], 0.3, CTRL_C, 0.3, *REST]),
    "Ctrl-C twice": ("", [KEY[:HALF], 0.3, CTRL_C, 0.3, REST[0], CTRL_C, 0.4, REST[2]]),
    "Ctrl-Z": ("", [KEY[:HALF], 0.3, "\x1a", 0.3, *REST]),
    "Ctrl-Backslash": ("", [KEY[:HALF], 0.3, "\x1c", 0.3, *REST]),
    "the end of the time": ("TMOUT=1 ", [KEY[:HALF], 1.5, *REST]),
    "pasted twice": ("", [KEY, KEY]),
    # Good without the throwing away too: it shows that the command ends.
    "a lost window": ("", [KEY[:HALF], 0.3, REST[0], GONE]),
}
THROWN_AWAY = "\n        verwirf\n"  # the line at the end of `mossd` that the null control of the job `pi` takes out


def states(said: str) -> list[dict[str, str]]:
    """The lists that `mossd setup` has shown: {step: state}."""
    found = []
    for part in said.split("So steht es:\n")[1:]:
        rows = [line for line in part.split("\n\n")[0].splitlines() if line.startswith("  ")]
        found.append({row[18:].split(":")[0]: row[2:18].strip() for row in rows})
    return found


class Shell:
    def __init__(self, home: Path) -> None:
        self.screen = ""
        self.history = home / "history"
        env = {"HOME": str(home), "HISTFILE": str(self.history), "PS1": PROMPT, "TERM": "dumb", "LC_ALL": "C.UTF-8"}
        env["PATH"] = os.environ["PATH"]
        self.pid, self.end = pty.fork()
        if self.pid == 0:
            os.chdir(home)
            os.execve("/bin/bash", ["bash", "--noprofile", "--norc", "-i"], env)  # noqa: S606 - a fixed command
        os.set_blocking(self.end, False)

    def look(self, seconds: float) -> bool:
        """Take in what the screen shows. False: the shell has ended."""
        if select.select([self.end], [], [], seconds)[0]:
            try:
                new = os.read(self.end, 65536)
            except OSError:  # Linux says so when the other side is closed
                return False
            self.screen += new.decode(errors="replace")
            return bool(new)
        return True

    def wait(self, text: str, times: int = 1, seconds: float = 30) -> None:
        end = time.monotonic() + seconds
        while self.screen.count(text) < times:
            assert time.monotonic() < end, f"no {text!r}: {self.screen}"
            assert self.look(0.2), self.screen

    def type(self, text: str) -> None:
        """In small pieces, as they come through `ssh`, and reading meanwhile: a full terminal takes nothing."""
        left = text.encode()
        end = time.monotonic() + 30
        while left:
            assert time.monotonic() < end, f"nobody reads: {self.screen}"
            if select.select([], [self.end], [], 0.1)[1]:
                with contextlib.suppress(BlockingIOError):
                    left = left[os.write(self.end, left[:200]) :]
            self.look(0)


def paste(home: Path, command: str, pieces: Iterable[str | float], asks: str = ASKED) -> tuple[str, str]:
    """Types the command, and when it asks the pieces, with pauses. Returns the screen and the history.
    With an empty `asks` the pieces come at once."""
    shell = Shell(home)
    try:
        shell.wait(PROMPT)
        shell.type(f"{command}\n")
        shell.wait(asks)
        for piece in pieces:
            if piece == GONE:
                os.close(shell.end)
                shell.end = -1
            elif isinstance(piece, str):
                shell.type(piece)
            else:
                end = time.monotonic() + piece
                while (rest := end - time.monotonic()) > 0:
                    shell.look(rest)
        if shell.end != -1:
            shell.wait(PROMPT, 2)
            end = time.monotonic() + 20
            again = 0.0
            while shell.look(0.2):
                assert time.monotonic() < end, shell.screen
                if time.monotonic() > again:  # a shell that is still busy with leaked lines can lose this one
                    again = time.monotonic() + 2
                    with contextlib.suppress(OSError):  # it has ended meanwhile
                        shell.type("exit\n")
        end = time.monotonic() + 20
        while os.waitpid(shell.pid, os.WNOHANG) == (0, 0):
            assert time.monotonic() < end, "the shell does not end"
            time.sleep(0.05)
        shell.pid = 0
    finally:
        if shell.end != -1:
            os.close(shell.end)
        if shell.pid:
            with contextlib.suppress(ProcessLookupError):
                os.kill(shell.pid, signal.SIGKILL)
            os.waitpid(shell.pid, 0)
    return shell.screen, shell.history.read_text() if shell.history.exists() else ""
