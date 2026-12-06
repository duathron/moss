#!/bin/sh
# The check list. CI and humans run only this script.
set -eu

step() {
    name=$1
    shift
    echo "check.sh: step $name"
    "$@" || {
        echo "check.sh: FAILED at $name" >&2
        exit 1
    }
}

step sync uv sync --locked
step format uv run ruff format --check .
step lint uv run ruff check .
step pytest uv run pytest

echo "check.sh: OK"
