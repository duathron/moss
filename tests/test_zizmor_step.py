"""Part 0k-1, row 4: zizmor in scripts/check.sh.

zizmor (fixed version, dev dependency, locked with hashes) reads `.github/workflows/*.yml` in `check.sh`, offline.
`.github/zizmor.yml` names the audits that run, the online audits that are skipped (each with a reason) and would
hold every ignore (each with a reason). Four kinds of test:

* text pins on the `step zizmor` line of check.sh (a missing step, a missing `--offline`, a moved step: red);
* text pins on the config (every skipped audit has a reason, the run list is there, no `ignore:` without a reason,
  no `# zizmor: ignore` comment in any file of the workflows directory);
* the real zizmor binary against the real workflows (green) and against a planted template injection (red), also
  when an ignore file names the planted workflow (GitHub runs a force-added workflow all the same);
* the consistency of the config with what zizmor itself reports: the audits it schedules are exactly the listed
  ones, the audits it skips offline are exactly the disabled ones. A new audit after a version bump, or an audit
  switched off by a config edit, is red until the file is reviewed.

All fixtures are synthetic. No network: zizmor runs with `--offline`.
"""

import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CHECK = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")
CONFIG = (ROOT / ".github" / "zizmor.yml").read_text(encoding="utf-8")
ZIZMOR = Path(sys.executable).parent / "zizmor"  # the locked dev dependency in the project venv
VERSION = "1.33.1"

GOLDEN_STEP = (
    "step zizmor uv run zizmor --offline --no-progress --persona=regular --strict-collection "
    "--collect=all --config .github/zizmor.yml .github/workflows/"
)
RUN_HEAD = "# Audits that run (offline):"
SKIP_HEAD = "rules:"

INJECTION = (
    "name: planted\n"
    "on:\n"
    "  pull_request:\n"
    "permissions:\n"
    "  contents: read\n"
    "jobs:\n"
    "  j:\n"
    "    runs-on: ubuntu-24.04\n"
    "    steps:\n"
    '      - run: echo "${{ github.event.pull_request.title }}"\n'
)
CLEAN = INJECTION.replace("${{ github.event.pull_request.title }}", "hello")


# ---- the check.sh step ---------------------------------------------------------------------------------------


def step_problems(text: str) -> set[str]:
    lines = text.splitlines()
    at = [i for i, ln in enumerate(lines) if ln.startswith("step zizmor ")]

    def first(head: str) -> int | None:
        return next((i for i, ln in enumerate(lines) if ln.startswith(head)), None)

    lint, pytest_at = first("step lint "), first("step pytest ")
    return {
        name
        for name, ok in {
            "exactly one zizmor step": len(at) == 1,
            "golden step line": [lines[i] for i in at] == [GOLDEN_STEP],
            "offline flag": any(" --offline " in ln for ln in lines if ln.startswith("step zizmor ")),
            "after lint, before pytest": bool(at) and None not in (lint, pytest_at) and lint < at[0] < pytest_at,
        }.items()
        if not ok
    }


def test_the_check_script_has_the_golden_zizmor_step():
    assert step_problems(CHECK) == set()


STEP_MUTANTS = [
    ("--offline removed", GOLDEN_STEP, GOLDEN_STEP.replace(" --offline", ""), "offline flag"),
    ("--offline removed (golden)", GOLDEN_STEP, GOLDEN_STEP.replace(" --offline", ""), "golden step line"),
    ("step removed", GOLDEN_STEP + "\n", "", "exactly one zizmor step"),
    ("step commented out", GOLDEN_STEP, "# " + GOLDEN_STEP, "exactly one zizmor step"),
    ("step made soft", GOLDEN_STEP, GOLDEN_STEP + " || true", "golden step line"),
    ("config dropped", " --config .github/zizmor.yml", "", "golden step line"),
    ("config disabled", " --config .github/zizmor.yml", " --no-config", "golden step line"),
    ("persona changed", "--persona=regular", "--persona=auditor", "golden step line"),
    ("collection not strict", " --strict-collection", "", "golden step line"),
    ("ignore files respected", " --collect=all", "", "golden step line"),
    ("other directory", " .github/workflows/", " .github/", "golden step line"),
    ("version-less runner", "step zizmor uv run zizmor", "step zizmor zizmor", "golden step line"),
]


@pytest.mark.parametrize(("label", "old", "new", "pin"), STEP_MUTANTS, ids=[m[0] for m in STEP_MUTANTS])
def test_null_control_each_step_mutation_turns_its_pin_red(label, old, new, pin):
    assert CHECK.count(old) == 1, label
    assert pin in step_problems(CHECK.replace(old, new, 1))


def test_null_control_a_step_after_pytest_is_red():
    moved = CHECK.replace(GOLDEN_STEP + "\n", "", 1).replace("step count ", GOLDEN_STEP + "\nstep count ", 1)
    assert "after lint, before pytest" in step_problems(moved)


def test_null_control_a_second_zizmor_step_is_red():
    doubled = CHECK.replace(GOLDEN_STEP + "\n", GOLDEN_STEP + "\n" + GOLDEN_STEP + "\n", 1)
    assert "exactly one zizmor step" in step_problems(doubled)


# ---- the config ----------------------------------------------------------------------------------------------


def parse_config(text: str) -> tuple[list[str], dict[str, str], set[str]]:
    """(audits that run, {skipped audit: reason}, problems)."""
    lines = text.splitlines()
    problems: set[str] = set()
    run: list[str] = []
    if RUN_HEAD in lines:
        for ln in lines[lines.index(RUN_HEAD) + 1 :]:
            m = re.fullmatch(r"#   ([a-z][a-z-]*)", ln)
            if not m:
                break
            run.append(m.group(1))
    else:
        problems.add("run list missing")
    skipped: dict[str, str] = {}
    at = lines.index(SKIP_HEAD) if SKIP_HEAD in lines else None
    if at is None:
        problems.add("rules section missing")
        return run, skipped, problems
    body = lines[at + 1 :]
    for i, ln in enumerate(body):
        head = re.fullmatch(r"  ([a-z][a-z-]*):", ln)
        if head:
            name = head.group(1)
            prev = body[i - 1] if i else ""
            reason = prev.removeprefix("  # reason:").strip() if prev.startswith("  # reason:") else ""
            if len(reason) < 20:
                problems.add(f"no reason for {name}")
            if body[i + 1 : i + 2] != ["    disable: true"]:
                problems.add(f"{name} is not a plain disable")
            skipped[name] = reason
        elif ln.strip() and not ln.startswith(("  #", "    disable: true")):
            problems.add(f"unexpected line: {ln.strip()}")
    for i, ln in enumerate(lines):
        if re.match(r"\s*(-\s*)?ignore\s*:", ln) and not (i and lines[i - 1].lstrip().startswith("# reason:")):
            problems.add("ignore without a reason")
    if len(run) != len(set(run)) or run != sorted(run):
        problems.add("run list not sorted and unique")
    if set(run) & set(skipped):
        problems.add("an audit is both run and skipped")
    return run, skipped, problems


def test_the_config_is_well_formed():
    run, skipped, problems = parse_config(CONFIG)
    assert problems == set()
    assert len(run) == 37
    assert sorted(skipped) == [
        "impostor-commit",
        "known-vulnerable-actions",
        "ref-confusion",
        "ref-version-mismatch",
        "stale-action-refs",
    ]


def test_the_config_names_the_pinned_version():
    assert f"zizmor {VERSION}" in CONFIG
    assert f'"zizmor=={VERSION}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


CONFIG_MUTANTS = [
    (
        "reason removed",
        next(ln for ln in CONFIG.splitlines(keepends=True) if ln.startswith("  # reason:") and "pinned commit" in ln),
        "",
        "no reason for impostor-commit",
    ),
    (
        "reason too short",
        "asks the GitHub API for known advisories of the pinned actions; no network in check.sh.",
        "online.",
        "no reason for known-vulnerable-actions",
    ),
    (
        "ignore without a reason",
        "rules:\n",
        "rules:\n  # a note, not a reason\n  template-injection:\n    ignore:\n      - ci.yml:10\n",
        "ignore without a reason",
    ),
    ("run list head removed", RUN_HEAD + "\n", "", "run list missing"),
    ("rules section removed", "rules:\n", "", "rules section missing"),
    (
        "an offline audit added to the skip list",
        "rules:\n",
        "rules:\n  # reason: pretends to need the network, but it does not; a planted skip.\n"
        "  template-injection:\n    disable: true\n",
        "an audit is both run and skipped",
    ),
    (
        "skip without disable",
        "  impostor-commit:\n    disable: true\n",
        "  impostor-commit:\n    disable: false\n",
        "impostor-commit is not a plain disable",
    ),
]


@pytest.mark.parametrize(("label", "old", "new", "pin"), CONFIG_MUTANTS, ids=[m[0] for m in CONFIG_MUTANTS])
def test_null_control_each_config_mutation_turns_its_pin_red(label, old, new, pin):
    assert CONFIG.count(old) == 1, label
    assert pin in parse_config(CONFIG.replace(old, new, 1))[2]


def workflow_ignore_comments(root: Path) -> list[str]:
    """Every file of the workflows directory, whatever its suffix, with the one spelling that 1.33.1 honours."""
    return [
        p.name
        for p in sorted((root / ".github" / "workflows").iterdir())
        if p.is_file() and "zizmor: ignore" in p.read_text("utf-8", errors="replace")
    ]


def test_no_workflow_carries_an_inline_zizmor_ignore():
    assert workflow_ignore_comments(ROOT) == []
    assert (ROOT / ".github" / "workflows" / "ci.yml").is_file()


def test_null_control_an_inline_ignore_comment_is_seen(tmp_path):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "x.yml").write_text("name: x\n# zizmor: ignore[template-injection]\n", encoding="utf-8")
    assert workflow_ignore_comments(tmp_path) == ["x.yml"]


@pytest.mark.parametrize("name", ["x.yaml", "x.YML", ".x.yml"])
def test_an_inline_ignore_is_seen_in_every_file_of_the_directory(tmp_path, name):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "clean.yaml").write_text(CLEAN, encoding="utf-8")
    (wf / name).write_text("name: x\n# zizmor: ignore[template-injection]\n", encoding="utf-8")
    assert workflow_ignore_comments(tmp_path) == [name]


# ---- the real binary -----------------------------------------------------------------------------------------


def step_argv(text: str = CHECK, *extra: str) -> list[str]:
    """The argv of the real check.sh step, with the project's zizmor in place of `uv run zizmor`."""
    line = next(ln for ln in text.splitlines() if ln.startswith("step zizmor "))
    tokens = shlex.split(line)
    assert tokens[:4] == ["step", "zizmor", "uv", "run"]
    assert tokens[4] == "zizmor"
    return [str(ZIZMOR), *tokens[5:-1], *extra, tokens[-1]]


def run_zizmor(argv: list[str], cwd: Path, home: Path) -> subprocess.CompletedProcess[str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "NO_COLOR": "1"}
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=60, check=False)


def fixture_repo(tmp_path: Path, workflows: dict[str, str], config: str = CONFIG, name: str = "repo") -> Path:
    repo = tmp_path / name
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "zizmor.yml").write_text(config, encoding="utf-8")
    for name, text in workflows.items():
        (repo / ".github" / "workflows" / name).write_text(text, encoding="utf-8")
    return repo


def test_the_pinned_version_is_installed():
    done = subprocess.run([str(ZIZMOR), "--version"], capture_output=True, text=True, timeout=30, check=False)
    assert done.stdout.strip() == f"zizmor {VERSION}"


@pytest.mark.timeout(90)
def test_the_real_workflows_pass(tmp_path):
    done = run_zizmor(step_argv(), ROOT, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "No findings to report" in done.stdout


@pytest.mark.timeout(90)
def test_a_planted_template_injection_is_red(tmp_path):
    repo = fixture_repo(tmp_path, {"planted.yml": INJECTION})
    done = run_zizmor(step_argv(), repo, tmp_path)
    assert done.returncode != 0
    assert "template-injection" in done.stdout + done.stderr


@pytest.mark.timeout(90)
def test_null_control_the_same_fixture_without_the_injection_is_green(tmp_path):
    clean = INJECTION.replace("${{ github.event.pull_request.title }}", "hello")
    repo = fixture_repo(tmp_path, {"planted.yml": clean})
    done = run_zizmor(step_argv(), repo, tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.timeout(90)
def test_a_malformed_workflow_is_red_not_skipped(tmp_path):
    clean = INJECTION.replace("${{ github.event.pull_request.title }}", "hello")
    repo = fixture_repo(tmp_path, {"ok.yml": clean, "broken.yml": "name: broken\njobs: [\n"})
    done = run_zizmor(step_argv(), repo, tmp_path)
    assert done.returncode != 0


@pytest.mark.timeout(90)
def test_null_control_without_strict_collection_a_malformed_workflow_is_only_a_warning(tmp_path):
    clean = INJECTION.replace("${{ github.event.pull_request.title }}", "hello")
    repo = fixture_repo(tmp_path, {"ok.yml": clean, "broken.yml": "name: broken\njobs: [\n"})
    loose = [a for a in step_argv() if a != "--strict-collection"]
    assert len(loose) == len(step_argv()) - 1
    assert run_zizmor(loose, repo, tmp_path).returncode == 0


PLANTED = ".github/workflows/planted.yml"
# of the ignore files in the repository zizmor 1.33.1 respects only this one (directory as input), not the root one
NESTED_IGNORE = (".github/workflows/.gitignore", "planted.yml")
IGNORE_FILES = [NESTED_IGNORE, (".gitignore", PLANTED)]


def ignored_but_tracked_repo(tmp_path: Path, ignore_file: str, entry: str) -> Path:
    """A real git repository: an ignore file names `planted.yml`, which is force-added, so GitHub would run it."""
    repo = fixture_repo(tmp_path, {"ok.yml": CLEAN, "planted.yml": INJECTION})
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"}

    def git(*args: str) -> str:
        argv = ["/usr/bin/git", *args]
        return subprocess.run(argv, cwd=repo, env=env, capture_output=True, text=True, timeout=30, check=True).stdout

    git("init", "-q")
    (repo / ignore_file).write_text(entry + "\n", encoding="utf-8")
    git("add", "-A")
    git("add", "-f", PLANTED)
    assert PLANTED in git("ls-files").splitlines()
    return repo


@pytest.mark.timeout(90)
@pytest.mark.parametrize(("ignore_file", "entry"), IGNORE_FILES, ids=[f[0] for f in IGNORE_FILES])
def test_an_ignored_but_tracked_workflow_is_still_scanned(tmp_path, ignore_file, entry):
    done = run_zizmor(step_argv(), ignored_but_tracked_repo(tmp_path, ignore_file, entry), tmp_path)
    assert done.returncode != 0
    assert "template-injection" in done.stdout + done.stderr


@pytest.mark.timeout(90)
def test_null_control_without_collect_all_the_ignored_workflow_is_missed(tmp_path):
    respecting = [a for a in step_argv() if a != "--collect=all"]
    assert len(respecting) == len(step_argv()) - 1
    done = run_zizmor(respecting, ignored_but_tracked_repo(tmp_path, *NESTED_IGNORE), tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr


# zizmor 1.33.1 honours only `# zizmor: ignore[...]` (one space each, lower case), in these forms; each row proves
# it (the finding is gone)
HONOURED_IGNORES = [
    "# zizmor: ignore[template-injection]",
    "# zizmor: ignore[template-injection] a reason",
    "# zizmor: ignore[artipacked,template-injection]",
    "# a note # zizmor: ignore[template-injection]",
    "## zizmor: ignore[template-injection]",
]


def commented_injection(tmp_path: Path, comment: str) -> Path:
    return fixture_repo(tmp_path, {"planted.yaml": INJECTION.removesuffix("\n") + f" {comment}\n"})


@pytest.mark.timeout(90)
@pytest.mark.parametrize("comment", HONOURED_IGNORES)
def test_an_inline_ignore_that_the_tool_honours_is_caught_by_the_text_pin(tmp_path, comment):
    repo = commented_injection(tmp_path, comment)
    assert run_zizmor(step_argv(), repo, tmp_path).returncode == 0
    assert workflow_ignore_comments(repo) == ["planted.yaml"]


@pytest.mark.timeout(90)
def test_null_control_a_plain_comment_does_not_hide_the_finding(tmp_path):
    repo = commented_injection(tmp_path, "# a plain note")
    done = run_zizmor(step_argv(), repo, tmp_path)
    assert done.returncode != 0
    assert "template-injection" in done.stdout + done.stderr


@pytest.mark.timeout(90)
def test_a_planted_ignore_in_the_config_without_a_reason_is_caught_by_the_text_pin(tmp_path):
    muted = CONFIG.replace("rules:\n", "rules:\n  template-injection:\n    ignore:\n      - planted.yml\n", 1)
    assert "ignore without a reason" in parse_config(muted)[2]
    repo = fixture_repo(tmp_path, {"planted.yml": INJECTION}, config=muted)
    # the muted config really does hide the finding: the tool alone would not have caught it
    assert run_zizmor(step_argv(), repo, tmp_path).returncode == 0


@pytest.mark.timeout(90)
def test_null_control_a_disabled_offline_audit_hides_its_finding_so_the_skip_list_must_be_pinned(tmp_path):
    off = CONFIG.replace(
        "rules:\n",
        "rules:\n  # reason: a planted skip of a real offline audit, to be caught.\n"
        "  template-injection:\n    disable: true\n",
        1,
    )
    repo = fixture_repo(tmp_path, {"planted.yml": INJECTION}, config=off)
    assert run_zizmor(step_argv(), repo, tmp_path).returncode == 0
    assert "skip list equals the online audits" in consistency_problems(off, tmp_path)


# ---- the config against the tool itself ---------------------------------------------------------------------


def reported(done: subprocess.CompletedProcess[str]) -> tuple[set[str], set[str]]:
    text = done.stdout + done.stderr
    scheduled = set(re.findall(r"scheduling ([a-z-]+) on ", text))
    skipped = set(re.findall(r"skipping ([a-z-]+): can't run without a GitHub API token", text))
    return scheduled, skipped


def consistency_problems(config: str, tmp_path: Path) -> set[str]:
    run, skipped, _ = parse_config(config)
    repo = fixture_repo(
        tmp_path, {"planted.yml": INJECTION.replace("${{ github.event.pull_request.title }}", "x")}, config, "cons"
    )
    scheduled, offline_skipped = reported(run_zizmor(step_argv(CHECK, "-vv"), repo, tmp_path))
    _, online = reported(
        run_zizmor([str(ZIZMOR), "--offline", "--no-config", "-vv", ".github/workflows/"], repo, tmp_path)
    )
    return {
        name
        for name, ok in {
            "run list equals the scheduled audits": set(run) == scheduled,
            "skip list equals the online audits": set(skipped) == online,
            "the online audits are skipped offline": online <= offline_skipped,
            "something runs": bool(scheduled),
        }.items()
        if not ok
    }


@pytest.mark.timeout(120)
def test_the_config_matches_what_zizmor_runs_and_skips(tmp_path):
    assert consistency_problems(CONFIG, tmp_path) == set()


@pytest.mark.timeout(120)
@pytest.mark.parametrize(
    ("label", "old", "new", "pin"),
    [
        (
            "an offline audit switched off",
            "rules:\n",
            "rules:\n  # reason: a planted skip of a real offline audit, to be caught.\n"
            "  template-injection:\n    disable: true\n",
            "skip list equals the online audits",
        ),
        (
            "an online audit dropped from the skip list",
            "  # reason: asks the GitHub API for known advisories of the pinned actions; no network in check.sh.\n"
            "  known-vulnerable-actions:\n    disable: true\n",
            "",
            "skip list equals the online audits",
        ),
        (
            "an audit missing from the run list",
            "#   template-injection\n",
            "",
            "run list equals the scheduled audits",
        ),
        (
            "an audit invented in the run list",
            "#   unsound-contains\n",
            "#   unsound-contains\n#   not-an-audit\n",
            "run list equals the scheduled audits",
        ),
    ],
    ids=["offline audit off", "online audit dropped", "run list short", "run list long"],
)
def test_null_control_a_config_that_disagrees_with_the_tool_is_red(tmp_path, label, old, new, pin):
    assert CONFIG.count(old) == 1, label
    assert pin in consistency_problems(CONFIG.replace(old, new, 1), tmp_path)
