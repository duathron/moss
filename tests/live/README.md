# tests/live

Live container tests (need a Docker daemon). They run through `tests/live/run.sh` in the CI job `container`
(part 0h, task 2) and are never collected by the normal `pytest` run (`addopts = "--ignore=tests/live"`).

## Ollama probe (part 1d-1)

`test_ollama_live.py` and `conftest.py` measure the LLM adapter against a real Ollama (rows L1-L7). Needs an Ollama
server with the model already installed; the probe never pulls. It refuses to start if a foreign model is loaded and
unloads only its own model at the end. Run it by hand, never in CI:

    MOSS_LIVE_MODEL=<installed model> uv run pytest -o addopts="" -p no:cacheprovider tests/live/test_ollama_live.py -s

`MOSS_LIVE_URL` (default `http://127.0.0.1:11434`) names the server; a private address is released for the run through
`netguard.allow_from_env`. The output holds numbers and names, never an address. `fixtures/chat_*.json` are the real
answers of L1; `tests/test_llm_wire.py` runs them through the validator in the normal suite.
