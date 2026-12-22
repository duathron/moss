# tests/live

Live container tests (need a Docker daemon). They run through `tests/live/run.sh` in the CI job `container`
(part 0h, task 2) and are never collected by the normal `pytest` run (`addopts = "--ignore=tests/live"`).

## Recorded answers

`fixtures/chat_*.json` are real answers of the old Ollama probe (part 1d-1, removed). `tests/test_llm_wire.py` runs them
through the validator in the normal suite.

### Known residual: cold start under load

`CALL_TIMEOUT` stays at 30 s (owner decision 2026-12-11), and the model is not kept warm. Measured cold starts of the
27B model were 21-24 s on an idle machine and above 30 s once under load (a first call returned `Failure("timeout")`
at 30.0 s, while the server finished loading afterwards). A message after idle time can therefore fall back to the code
parser. `keep_alive` (30 m) only delays unloading. Answer budget: `MAX_TEXT` 275 and `NUM_PREDICT` 160; the largest
natural answer used 121 tokens, all probe cases end with `done_reason=stop`, the largest body is 776 bytes.
