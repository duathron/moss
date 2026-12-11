"""Live probe setup (part 1d-1, task 4). Not collected by the normal run (`--ignore=tests/live`).

Run: `MOSS_LIVE_MODEL=<model> uv run pytest -o addopts="" -p no:cacheprovider tests/live/test_ollama_live.py -s`
`MOSS_LIVE_URL` (optional, default `http://127.0.0.1:11434`) names the Ollama server; nothing prints it.
"""

import os
from collections.abc import Iterator

import netguard
import pytest

DEFAULT_URL = "http://127.0.0.1:11434"


@pytest.fixture(scope="session")
def live_url() -> str:
    return os.environ.get("MOSS_LIVE_URL") or DEFAULT_URL


@pytest.fixture(scope="session")
def live_model() -> str:
    model = os.environ.get("MOSS_LIVE_MODEL")
    if not model:
        pytest.fail("set MOSS_LIVE_MODEL to the model that is already installed")
    return model


@pytest.fixture(autouse=True)
def _allow_the_live_server(live_url: str) -> Iterator[None]:
    # parses only; opens no connection. A loopback server needs no release, a private address does.
    with netguard.allow_from_env(live_url):
        yield
