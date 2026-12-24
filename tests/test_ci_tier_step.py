"""T19: pins on the `tier` step of .github/workflows/ci.yml.

No YAML parser is available without a new dependency, so the step is cut out of the text by its indentation.
The whole step is compared with ONE golden literal: any edit of the step (an appended `|| true` or `exit 0`, a
`shell:` or `continue-on-error:` line, a changed argument, a removed `tee`, text kept only in a comment) is red.
The step runs main's tier.py under `python3 -I -` with `set -o pipefail`, from the full ref
`refs/remotes/origin/main` (a short name `origin/main` can be shadowed by a tag; the base branch is author-chosen,
so main is hard-coded). Beside the literal, the pins cover what it cannot: one step named `tier`, the jobs
`check` and `pi`, the whole job `pi`, the daily schedule, no `continue-on-error`/`|| true` anywhere, nothing at
workflow level that reaches every job (`env`, `defaults`, wider permissions), no `pull_request_target`, the order
(after checkout, before setup-uv) and the `edited` trigger.
A behaviour witness runs the step's real `run:` block in a git fixture with a tag named `origin/main`.
"""

import contextlib
import os
import re
import signal
import subprocess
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
GOLDEN_STEP = "\n".join(
    [
        "      - name: tier",
        "        if: github.event_name == 'pull_request'",
        "        env:",
        "          PR_BODY: ${{ github.event.pull_request.body }}",
        "        run: |",
        "          set -o pipefail",
        '          git -c core.fsmonitor=false show "refs/remotes/origin/main:scripts/tier.py"'
        ' | python3 -I - "refs/remotes/origin/main" --declared-from-env PR_BODY'
        ' | tee -a "$GITHUB_STEP_SUMMARY"',
    ]
)

# The whole job `pi`, the last one of the file: GitHub counts a skipped required job as success.
GOLDEN_PI = """  pi:
    name: pi
    runs-on: ubuntu-26.04-arm
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - name: programs from Homebrew
        run: /home/linuxbrew/.linuxbrew/bin/brew install signal-cli python@3.14
      - name: set up the Pi and try its services
        run: sudo /home/linuxbrew/.linuxbrew/opt/python@3.14/bin/python3.14 tests/pi_system.py --ci
"""

# The run block of the step before the tag fix (short ref `origin/$BASE_REF`), the null control of the witness.
PRE_FIX_RUN = r"""set -o pipefail
git -c core.fsmonitor=false show "origin/$BASE_REF:scripts/tier.py" | python3 -I - "origin/$BASE_REF" --declared-from-env PR_BODY | tee -a "$GITHUB_STEP_SUMMARY"
"""  # noqa: E501


def tier_step(text: str) -> str:
    """The text of the step named `tier` (from its `- name:` line up to the next step), or ''."""
    lines = text.splitlines()
    if STEP_HEAD not in lines:
        return ""
    start = lines.index(STEP_HEAD)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("      - ")), len(lines))
    return "\n".join(lines[start:end])


def run_script(text: str) -> str:
    """The script of the step's `run: |` block, dedented."""
    lines = tier_step(text).splitlines()
    idx = lines.index("        run: |")
    return "\n".join(ln[10:] for ln in lines[idx + 1 :]) + "\n"


def failed_pins(text: str) -> set[str]:
    lines = text.splitlines()
    checkout = next((i for i, ln in enumerate(lines) if "actions/checkout@" in ln), None)
    setup_uv = next((i for i, ln in enumerate(lines) if "astral-sh/setup-uv@" in ln), None)
    head = lines.index(STEP_HEAD) if STEP_HEAD in lines else None
    jobs_at = text.find("\njobs:\n")
    job_names = [ln for ln in text[jobs_at:].splitlines()[2:] if ln.startswith("  ") and not ln.startswith("   ")]
    checks = {
        "golden step": tier_step(text) == GOLDEN_STEP,
        "one tier step": lines.count(STEP_HEAD) == 1,
        "the jobs": jobs_at >= 0 and [n for n in job_names if n.rstrip().endswith(":")] == ["  check:", "  pi:"],
        "golden pi job": text.partition("\n  pi:\n")[2] == GOLDEN_PI.removeprefix("  pi:\n"),
        "no continue-on-error": "continue-on-error" not in text,
        "no || true": "|| true" not in text,
        "after checkout, before setup-uv": None not in (head, checkout, setup_uv) and checkout < head < setup_uv,
        "edited re-runs CI": "types: [opened, synchronize, reopened, edited]" in text,
        # a workflow-level env/defaults reaches every job (BASH_ENV, shell, LD_PRELOAD ...)
        "no workflow-level env or defaults": not re.search(r"""^["']?(env|defaults)["']?\s*:""", text, re.MULTILINE),
        "no pull_request_target": "pull_request_target" not in text,
        "permissions contents read": text.count("permissions:") == 1 and "\npermissions:\n  contents: read\n" in text,
        "daily schedule": '  schedule:\n    - cron: "17 4 * * *"\n' in text,
    }
    return {name for name, ok in checks.items() if not ok}


def test_tier_step_pins_hold_on_the_real_ci_yml():
    assert failed_pins(CI) == set()


def test_null_control_pre_0m_2_ci_yml_fails_the_pins():
    bad = failed_pins(PRE_0M_2_CI)
    assert {"golden step", "one tier step", "after checkout, before setup-uv", "the jobs", "daily schedule"} <= bad


GIT_LINE = GOLDEN_STEP.splitlines()[-1]
SECOND_JOB = "\n  other:\n    runs-on: ubuntu-24.04-arm\n    steps:\n      - run: echo hi\n"
DUPLICATE = "\n      - name: tier\n        run: echo duplicate"

# (label, old text, new text, the pin that must go red)
MUTANTS = [
    ("|| true appended", GIT_LINE, GIT_LINE + " || true", "no || true"),
    (
        "continue-on-error",
        "        env:\n          PR_BODY",
        "        continue-on-error: true\n        env:\n          PR_BODY",
        "no continue-on-error",
    ),
    ("exit 0 appended", GIT_LINE, GIT_LINE + "\n          exit 0", "golden step"),
    (
        "shell sh",
        "        run: |\n          set -o",
        "        shell: sh {0}\n        run: |\n          set -o",
        "golden step",
    ),
    ("| cat; true", GIT_LINE, GIT_LINE + " | cat; true", "golden step"),
    ("-I only in a comment", "python3 -I -", "python3 - # python3 -I -", "golden step"),
    (
        "--declared kept in a comment",
        "--declared-from-env PR_BODY",
        "--declared HIGH # --declared-from-env PR_BODY",
        "golden step",
    ),
    ("BASE argument changed", '- "refs/remotes/origin/main" --declared', "- HEAD --declared", "golden step"),
    ("tee removed", ' | tee -a "$GITHUB_STEP_SUMMARY"', "", "golden step"),
    ("pipefail removed", "          set -o pipefail\n", "", "golden step"),
    ("pull_request guard removed", "        if: github.event_name == 'pull_request'\n", "", "golden step"),
    (
        "PR_BODY not via env",
        "          PR_BODY: ${{ github.event.pull_request.body }}",
        "          PR_BODY: x",
        "golden step",
    ),
    ("short ref again", '"refs/remotes/origin/main:scripts', '"origin/main:scripts', "golden step"),
    ("edited removed", "reopened, edited]", "reopened]", "edited re-runs CI"),
    (
        "workflow env",
        "permissions:\n  contents: read\n",
        "permissions:\n  contents: read\nenv:\n  BASH_ENV: /tmp/evil\n",
        "no workflow-level env or defaults",
    ),
    (
        "workflow defaults with a quoted key",
        "permissions:\n  contents: read\n",
        'permissions:\n  contents: read\n"defaults":\n  run:\n    shell: sh\n',
        "no workflow-level env or defaults",
    ),
    ("pull_request_target", "  pull_request:\n", "  pull_request_target:\n", "no pull_request_target"),
    (
        "permissions widened",
        "permissions:\n  contents: read\n",
        "permissions:\n  contents: write\n",
        "permissions contents read",
    ),
    ("pi job skipped", "    name: pi\n", "    name: pi\n    if: false\n", "golden pi job"),
    ("pi run line emptied", GOLDEN_PI.splitlines()[-1], '        run: ""', "golden pi job"),
]


@pytest.mark.parametrize(("label", "old", "new", "pin"), MUTANTS, ids=[m[0] for m in MUTANTS])
def test_null_control_each_mutation_turns_its_pin_red(label, old, new, pin):
    assert old in CI
    assert pin in failed_pins(CI.replace(old, new, 1))


def test_null_control_duplicate_tier_step_is_red():
    step = tier_step(CI)
    assert "one tier step" in failed_pins(CI.replace(step, step + DUPLICATE, 1))


def test_null_control_another_job_is_red():
    assert "the jobs" in failed_pins(CI + SECOND_JOB)


def test_null_control_missing_schedule_is_red():
    assert "daily schedule" in failed_pins(CI.replace("  schedule:\n", "  other:\n", 1))


def test_null_control_step_moved_after_setup_uv_is_red():
    moved = CI.replace(tier_step(CI) + "\n", "", 1) + tier_step(CI) + "\n"
    assert "after checkout, before setup-uv" in failed_pins(moved)


# ---- behaviour: the real run block against a tag named `origin/main` ----------------------------------------

GENV = {
    **{k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "PYTHON"))},
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
}
FAKE_TIER = "import sys\nprint('LIGHT')\nsys.exit(0)\n"


def git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(cwd), *args]
    return subprocess.run(
        cmd, check=True, capture_output=True, text=True, timeout=30, env=GENV, start_new_session=True
    ).stdout.strip()


@pytest.fixture
def shadowed_clone(tmp_path: Path) -> Path:
    """A clone whose refs/remotes/origin/main holds the real tier.py, a tag `origin/main` holding a fake one, and a
    HEAD that changes src/moss/store.py."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True, timeout=30, env=GENV)
    work = tmp_path / "work"
    (work / "scripts").mkdir(parents=True)
    (work / "src" / "moss").mkdir(parents=True)
    git(work, "init", "-q", "-b", "main")
    (work / "scripts" / "tier.py").write_text((ROOT / "scripts" / "tier.py").read_text(encoding="utf-8"))
    (work / "src" / "moss" / "store.py").write_text("x = 1\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "base")
    git(work, "remote", "add", "origin", str(remote))
    git(work, "push", "-q", "origin", "main")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True, timeout=30, env=GENV)
    git(clone, "checkout", "-q", "-b", "fake")
    (clone / "scripts" / "tier.py").write_text(FAKE_TIER)
    git(clone, "commit", "-q", "-am", "fake tier")
    git(clone, "tag", "origin/main")
    git(clone, "checkout", "-q", "-b", "pr", "main")
    (clone / "src" / "moss" / "store.py").write_text("x = 2\n")
    git(clone, "commit", "-q", "-am", "change store")
    assert git(clone, "rev-parse", "origin/main") != git(clone, "rev-parse", "refs/remotes/origin/main")  # shadowed
    return clone


def run_step(script: str, clone: Path, tmp_path: Path) -> tuple[int, str, str]:
    summary = tmp_path / "summary.md"
    summary.write_text("")
    env = {
        **GENV,
        "PR_BODY": "Tier: LIGHT",
        "BASE_REF": "main",
        "GITHUB_STEP_SUMMARY": str(summary),
    }
    proc = subprocess.Popen(
        ["bash", "-e", "-c", script],
        cwd=clone,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=30)
        return proc.returncode, out, summary.read_text()
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)


@pytest.mark.timeout(60)
def test_step_ignores_a_tag_named_origin_main(shadowed_clone: Path, tmp_path: Path):
    rc, out, summary = run_step(run_script(CI), shadowed_clone, tmp_path)
    assert rc == 3
    lines = out.splitlines()
    assert lines[0] == "HIGH"
    assert "file: src/moss/store.py  (not on the LIGHT list)" in lines
    assert summary.splitlines()[0] == "HIGH"


@pytest.mark.timeout(60)
def test_null_control_the_old_short_ref_run_block_follows_the_tag(shadowed_clone: Path, tmp_path: Path):
    rc, out, _ = run_step(PRE_FIX_RUN, shadowed_clone, tmp_path)
    assert rc == 0
    assert out == "LIGHT\n"
