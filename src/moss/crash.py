"""How moss ends (part V14). Python prints the whole message of an error nobody has caught, and that can be a text of
the family. Here only its kind and the place in the program come out."""

import contextlib
import logging
import signal
import sys
import threading
from pathlib import Path
from types import FrameType, TracebackType
from typing import Final

MAX_PLACES: Final = 8


def _say(kind: type[BaseException], trace: TracebackType | None) -> None:
    """Never raises, also not at Ctrl-C: Python would print the whole error then."""
    if issubclass(kind, KeyboardInterrupt):
        return
    with contextlib.suppress(BaseException):
        places = []
        while trace is not None:
            code = trace.tb_frame.f_code
            places.append(f"{Path(code.co_filename).name}:{trace.tb_lineno} {code.co_name}")
            trace = trace.tb_next
        where = " < ".join(places[: -MAX_PLACES - 1 : -1])
        print(f"moss: Unerwarteter Fehler: {kind.__name__} ({where})", file=sys.stderr, flush=True)


def keep_quiet() -> None:
    """For every start of a program of moss, before it does anything."""
    sys.excepthook = lambda kind, error, trace: _say(kind, trace)
    threading.excepthook = lambda args: _say(args.exc_type, args.exc_traceback)
    logging.raiseExceptions = False  # a line that cannot be written: `logging` would print the error it is about
    sys.unraisablehook = lambda args: _say(args.exc_type, args.exc_traceback)


def _stop(number: int, frame: FrameType | None) -> None:
    raise SystemExit(0)


def end_on_sigterm() -> None:
    """The stop of the system, like Ctrl-C: whatever runs is left through its own cleaning up. As the first process of
    a container or a service moss would not hear it at all without this."""
    signal.signal(signal.SIGTERM, _stop)


def hear_a_stop() -> None:
    """Whatever the starting program did: a process inherits which signals are blocked and which are ignored. Set the
    handler for SIGTERM before, if there is one: a stop that has waited comes at once."""
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT, signal.SIGTERM})
