# tests/live

Live container tests (need a Docker daemon). They run through `tests/live/run.sh` in the CI job `container`
(part 0h, task 2) and are never collected by the normal `pytest` run (`addopts = "--ignore=tests/live"`).
