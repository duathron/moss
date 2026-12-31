"""A stand-in for the package `litert_lm` of the small model, as far as `deploy/pi/model.py` uses it. Copied under that
name into a folder of its own by `test_pi_model.py` and `pi_system.py`. It loads nothing.

It says "ja" to a text with "Fieber". "lange" makes it work until it is cancelled, "hängt" for ever, "kaputt" makes it
fail with the text in its message. In the folder for the prepared weights it keeps `events`: each question, and that the
engine was closed. While a file `wait` lies there it is still loading; with a file `broken` it does not load. Like the
real one it crashes when the engine is closed before a conversation.
"""

import enum
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace


def _same(**settings):
    return SimpleNamespace(**settings)


ConstrainedDecodingConfig = SamplerConfig = ThinkingConfig = _same
interfaces = SimpleNamespace(CPU=_same)
LiteRtLmConstraintProviderType = SimpleNamespace(LL_GUIDANCE=1)
ResponseFormat = SimpleNamespace(regex=lambda pattern: pattern, json=lambda schema: schema)


class LogSeverity(enum.IntEnum):
    SILENT = 1000


def set_min_log_severity(severity):
    assert severity is LogSeverity.SILENT


class Conversation:
    def __init__(self, engine, origin=None):
        self.origin, self.first = origin, None
        self.engine, self.is_cancelled, self.heard = engine, False, ""
        engine.talks.append(self)

    def clone(self):
        return Conversation(self.engine, self)

    def __enter__(self):
        return self

    def __exit__(self, *problem):
        self.close()

    @property
    def token_count(self):
        return 177 + len(self.heard) // 2

    def send_message(self, text, response_format):
        self.heard += text  # with an earlier question still in it the next answer would be a wrong one
        assert self.token_count < 2560
        if self.origin and self.heard == text:
            assert text != self.origin.first, "Unprocessed token is null."  # as the real one does
            self.origin.first = self.origin.first or text
        self.engine.note("asked")
        if "kaputt" in text:
            os.write(2, text.encode())  # so does the real one, whatever the severity
            raise RuntimeError(text)
        end = time.monotonic() + (20 if "lange" in text else 0)
        while time.monotonic() < end or "hängt" in text:
            if self.is_cancelled and "hängt" not in text:
                raise RuntimeError("cancelled")
            time.sleep(0.01)
        said = "ja" if "Fieber" in self.heard else "nein"
        if response_format != "(ja|nein)":
            said = json.dumps({"absicht": "unklar", "zeit": None, "text": json.loads(text)["Heute"]})
        return {"content": [{"type": "text", "text": said}]}

    def cancel_process(self):
        self.is_cancelled = True

    def close(self):
        if self in self.engine.talks:
            self.engine.talks.remove(self)


class Engine:
    def __init__(self, model, backend, max_num_tokens, cache_dir):
        self.folder, self.talks = Path(cache_dir), []
        while (self.folder / "wait").exists():
            time.sleep(0.01)
        if (self.folder / "broken").exists():
            raise RuntimeError("no such model")

    def note(self, what):
        with (self.folder / "events").open("a") as events:
            events.write(f"{what}\n")

    def create_conversation(self, **settings):
        return Conversation(self)

    def close(self):
        if self.talks:
            os._exit(139)
        self.note("closed")
