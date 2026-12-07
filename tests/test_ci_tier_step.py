"""T19: text pins on the `tier` step of .github/workflows/ci.yml.

No YAML parser is available without a new dependency, so the step is cut out of the text by its indentation.
The pins check the shape that makes the step safe: the BASE branch's tier.py runs under `python3 -I -`, with
`set -o pipefail` (so the exit code of tier.py survives the pipe), the PR body and base ref come in through `env:`
(never through `${{ }}` inside `run:`), and the step runs after checkout and before any PR code (setup-uv, check.sh).
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

# The ci.yml of main before part 0m-2 (git show 8c00338:.github/workflows/ci.yml), the null control.
PRE_0M_2_CI = r"""name: ci

on:
  pull_request:
    types: [opened, synchronize, reopened, edited]
  push:
    branches: [main]

permissions:
  contents: read

concurrency:
  group: ci-${{ github.event_name }}-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  check:
    name: check
    runs-on: ubuntu-24.04-arm
    timeout-minutes: 15
    env:
      UV_PYTHON: "3.14"
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
        with:
          version: "0.13.7"
          enable-cache: false
      - run: sh scripts/check.sh
      - name: leakcheck
        env:
          MOSS_LEAK_KEY: ${{ secrets.MOSS_LEAK_KEY }}
          MOSS_LEAK_HASHES: ${{ secrets.MOSS_LEAK_HASHES }}
          MOSS_PR_TITLE: ${{ github.event.pull_request.title }}
        run: uv run --frozen python -m moss.leakcheck ci
"""

STEP_HEAD = "      - name: tier"


def tier_step(text: str) -> list[str]:
    """The lines of the step named `tier` (from its `- name:` line up to the next step), or []."""
    lines = text.splitlines()
    if STEP_HEAD not in lines:
        return []
    start = lines.index(STEP_HEAD)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("      - ")), len(lines))
    return lines[start:end]


def run_block(step: list[str]) -> list[str]:
    """The lines after `run: |` (the script body)."""
    idx = [i for i, ln in enumerate(step) if ln == "        run: |"]
    return step[idx[0] + 1 :] if idx else []


def env_block(step: list[str]) -> list[str]:
    idx = [i for i, ln in enumerate(step) if ln == "        env:"]
    if not idx:
        return []
    out = []
    for ln in step[idx[0] + 1 :]:
        if not ln.startswith("          "):
            break
        out.append(ln.strip())
    return out


def failed_pins(text: str) -> set[str]:
    step = tier_step(text)
    run = "\n".join(run_block(step))
    lines = text.splitlines()
    checkout = next((i for i, ln in enumerate(lines) if "actions/checkout@" in ln), None)
    setup_uv = next((i for i, ln in enumerate(lines) if "astral-sh/setup-uv@" in ln), None)
    head = lines.index(STEP_HEAD) if STEP_HEAD in lines else None
    bad = set()
    checks = {
        "step exists": bool(step),
        "python3 -I -": "python3 -I -" in run,
        "set -o pipefail": [ln.strip() for ln in run_block(step)][:1] == ["set -o pipefail"],
        "BASE_REF via env": "BASE_REF: ${{ github.base_ref }}" in env_block(step),
        "PR_BODY via env": "PR_BODY: ${{ github.event.pull_request.body }}" in env_block(step),
        "no expression in run": bool(run) and "${{" not in run,
        "base copy of tier.py": 'show "origin/$BASE_REF:scripts/tier.py"' in run,
        "declared from env": "--declared-from-env PR_BODY" in run,
        "only on pull_request": "        if: github.event_name == 'pull_request'" in step,
        "after checkout, before setup-uv": None not in (head, checkout, setup_uv) and checkout < head < setup_uv,
        "edited re-runs CI": "types: [opened, synchronize, reopened, edited]" in text,
    }
    for name, ok in checks.items():
        if not ok:
            bad.add(name)
    return bad


def test_tier_step_pins_hold_on_the_real_ci_yml():
    assert failed_pins(CI) == set()


def test_null_control_pre_0m_2_ci_yml_fails_the_pins():
    bad = failed_pins(PRE_0M_2_CI)
    assert "step exists" in bad
    assert "after checkout, before setup-uv" in bad
    assert "python3 -I -" in bad
    assert "set -o pipefail" in bad


MUTANTS = [
    ("python3 -I -", "python3 -I -", "python3 -"),
    ("set -o pipefail", "set -o pipefail", "set -e"),
    ("BASE_REF via env", "BASE_REF: ${{ github.base_ref }}", "BASE_REF: main"),
    ("PR_BODY via env", "PR_BODY: ${{ github.event.pull_request.body }}", "PR_BODY: x"),
    ("no expression in run", 'show "origin/$BASE_REF:', 'show "origin/${{ github.base_ref }}:'),
    ("base copy of tier.py", 'show "origin/$BASE_REF:scripts/tier.py"', "show HEAD:scripts/tier.py"),
    ("declared from env", "--declared-from-env PR_BODY", "--declared HIGH"),
    ("only on pull_request", "        if: github.event_name == 'pull_request'\n", ""),
    ("edited re-runs CI", "reopened, edited]", "reopened]"),
]


@pytest.mark.parametrize(("pin", "old", "new"), MUTANTS)
def test_null_control_each_mutation_turns_its_pin_red(pin, old, new):
    assert old in CI
    assert pin in failed_pins(CI.replace(old, new, 1))


def test_null_control_step_moved_after_setup_uv_is_red():
    step = "\n".join(tier_step(CI)) + "\n"
    moved = CI.replace(step, "", 1) + step
    assert "after checkout, before setup-uv" in failed_pins(moved)
