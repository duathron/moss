"""Part 0h, row C1: pins on the job `container` of .github/workflows/ci.yml.

Same idea as test_ci_tier_step.py: the whole job is compared with ONE golden literal, so any edit of the job (an
appended `|| true`, a `shell:` or `continue-on-error:` line, a short ref, a changed argument, text kept only in a
comment) is red. Beside the literal, the pins cover what it cannot: the job `check` holds no container step, the job
`container` has no setup-uv, check.sh, leakcheck, env, secrets or `${{ }}`, no step calls `record`, and the workflow
has `permissions: contents: read` and a daily schedule.

The main-copy step runs `main`'s container_check.sh and container_policy.py against the PR (PR content still runs
inside Docker during that step; the live step after it runs the PR's tests/live Python on the host). A behaviour
witness runs its real `run:` block in git fixtures (both files on main, none, one, and no origin/main at all).

Task 2b removed the temporary record step (`TEMP-record-0h`, ending in `upload-artifact`); one test pins its
absence, and the helpers that split the file at TEMP_MARKER stay so that a re-added block is red.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

TEMP_MARKER = "      # TEMPORARY (task 2b): removed before ready-for-review; C1 pins its absence"
JOB_HEAD = "\n  container:\n"
CHECK_HEAD = "\n  check:\n"

GOLDEN_JOB = r"""  container:
    name: container
    runs-on: ubuntu-24.04-arm
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      # The check step below runs main's copies of container_check.sh and container_policy.py, so a PR cannot
      # change how it is judged; the policy is a stdlib file run by the script as `python3 -I`.
      # PR content still executes inside Docker during that step: the builder's `uv sync` and build backend (with
      # network) and the smoke container. The live step after it runs the PR's own tests/live Python on the
      # runner host, without any secret.
      # The full ref refs/remotes/origin/main is used on purpose: a short name `origin/main` can be shadowed by
      # a tag of that name (checkout with fetch-depth 0 fetches all tags). main is hard-coded because the base
      # branch of a PR is author-chosen. No step env and no expression syntax inside run:.
      # Both files must be on main as regular files (mode 100644 or 100755); any other listing (none, only one, a
      # symlink, a directory, a submodule) is red. A PR never runs its own copy as the judge, even when it deletes
      # the files. Every failure of the next lines fails the step; nothing softens an exit code.
      # GIT_NO_REPLACE_OBJECTS is exported inside the run block (a step env is forbidden above): a planted
      # refs/replace entry cannot swap the bytes that `git show` returns for main's files.
      - name: container check (main's copy)
        shell: bash
        run: |
          set -o pipefail
          export GIT_NO_REPLACE_OBJECTS=1
          git -c core.fsmonitor=false rev-parse --verify refs/remotes/origin/main
          listing=$(git -c core.fsmonitor=false ls-tree --format='%(objectmode) %(path)' refs/remotes/origin/main -- scripts/container_check.sh scripts/container_policy.py | sed 's/^100755 /100644 /')
          both=$'100644 scripts/container_check.sh\n100644 scripts/container_policy.py'
          if [ "$listing" = "$both" ]; then
            tmp=$(mktemp -d)
            git -c core.fsmonitor=false show refs/remotes/origin/main:scripts/container_check.sh > "$tmp/container_check.sh"
            git -c core.fsmonitor=false show refs/remotes/origin/main:scripts/container_policy.py > "$tmp/container_policy.py"
            /bin/sh "$tmp/container_check.sh" "$GITHUB_WORKSPACE" "$tmp/container_policy.py"
          else
            echo "container_check: both container_check.sh and container_policy.py must be regular files on main" >&2
            exit 1
          fi
      - name: live tests
        run: /bin/sh tests/live/run.sh"""  # noqa: E501

CRON = '  schedule:\n    - cron: "17 4 * * *"\n'


def split_temp(text: str) -> tuple[str, str]:
    """(the text before the TEMPORARY block, the block); the block is empty once task 2b removed it."""
    head, marker, tail = text.partition(TEMP_MARKER)
    return head.rstrip("\n"), marker + tail


def container_job(text: str) -> str:
    """The job `container` without the TEMPORARY block, or ''. It must be the last job of the file."""
    head = split_temp(text)[0]
    at = head.find(JOB_HEAD)
    return "" if at < 0 else head[at + 1 :]


def check_job(text: str) -> str:
    start = text.find(CHECK_HEAD)
    end = text.find(JOB_HEAD)
    return "" if start < 0 or end < start else text[start:end]


def failed_pins(text: str) -> set[str]:
    job = container_job(text)
    lines = job.splitlines()
    heads = ("actions/checkout@", "- name: container check (main's copy)", "- name: live tests")
    at = [next((i for i, ln in enumerate(lines) if h in ln), None) for h in heads]
    order = None not in at and at[0] < at[1] < at[2]
    jobs_at = text.find("\njobs:\n")
    job_names = [ln for ln in text[jobs_at:].splitlines()[2:] if ln.startswith("  ") and not ln.startswith("   ")]
    checks = {
        "golden job": job == GOLDEN_JOB,
        "order: checkout, main copy, live": order,
        "the jobs": jobs_at >= 0
        and [n for n in job_names if n.rstrip().endswith(":")] == ["  check:", "  pi:", "  container:"],
        "check has no container step": bool(check_job(text))
        and not re.search(r"container|docker|compose|live", check_job(text)),
        "no setup-uv in container": "setup-uv" not in job,
        "no check.sh or leakcheck in container": "check.sh" not in job.replace("container_check.sh", "")
        and "leakcheck" not in job,
        "no env in container": "env:" not in job,
        # row 2: exported inside the run block, as the first command after pipefail, never as a step env
        "replace objects off by export": "          set -o pipefail\n          export GIT_NO_REPLACE_OBJECTS=1\n" in job
        and job.count("GIT_NO_REPLACE_OBJECTS") == 2,
        # a workflow-level env/defaults reaches every job, `container` included (BASH_ENV, shell, LD_PRELOAD ...)
        "no workflow-level env or defaults": not re.search(r"""^["']?(env|defaults)["']?\s*:""", text, re.MULTILINE),
        "no secrets in container": "secrets." not in job,
        "no expression in container": "${{" not in job,
        "no record call": "record" not in job,
        "no continue-on-error": "continue-on-error" not in text,
        "no || true": "|| true" not in text,
        "no pull_request_target": "pull_request_target" not in text,
        "permissions contents read": text.count("permissions:") == 1 and "\npermissions:\n  contents: read\n" in text,
        "daily schedule": CRON in text and "\non:\n" in text and text.index(CRON) < text.index("\npermissions:\n"),
    }
    return {name for name, ok in checks.items() if not ok}


def test_container_job_pins_hold_on_the_real_ci_yml():
    assert failed_pins(CI) == set()


def test_golden_job_is_the_last_job_before_the_temp_block():
    job, temp = split_temp(CI)
    assert job.endswith(GOLDEN_JOB)
    assert temp == "" or temp.startswith(TEMP_MARKER)


# ---- null controls --------------------------------------------------------------------------------------------

MAIN_COPY_LINE = '            /bin/sh "$tmp/container_check.sh" "$GITHUB_WORKSPACE" "$tmp/container_policy.py"'
EXPORT_LINE = "          export GIT_NO_REPLACE_OBJECTS=1\n"
REV_PARSE_LINE = "          git -c core.fsmonitor=false rev-parse --verify refs/remotes/origin/main\n"
LS_TREE_FORMAT = "--format='%(objectmode) %(path)'"
CHECK_SH = "      - run: sh scripts/check.sh\n"
JOB_CHECKOUT = "          persist-credentials: false\n      # The check step below runs"
ELSE_LINE = '          else\n            echo "container_check: both'
BOOTSTRAP_BRANCH = (
    '          elif [ -z "$listing" ]; then\n'
    '            echo "container_check: bootstrap (PR copy)"\n'
    '            /bin/sh scripts/container_check.sh "$GITHUB_WORKSPACE" scripts/container_policy.py\n'
)

# (label, old text, new text, the pin that must go red). `old` must occur in the real file, in the right job.
MUTANTS = [
    (
        "container step moved into check",
        CHECK_SH,
        CHECK_SH + "      - run: /bin/sh scripts/container_check.sh . scripts/container_policy.py\n",
        "check has no container step",
    ),
    (
        "setup-uv added to container",
        JOB_CHECKOUT,
        "          persist-credentials: false\n      - uses: astral-sh/setup-uv@x # v1\n      # The container check runs",  # noqa: E501
        "no setup-uv in container",
    ),
    ("short ref", "rev-parse --verify refs/remotes/origin/main", "rev-parse --verify origin/main", "golden job"),
    ("|| true appended", MAIN_COPY_LINE, MAIN_COPY_LINE + " || true", "no || true"),
    (
        "continue-on-error",
        "        shell: bash\n",
        "        shell: bash\n        continue-on-error: true\n",
        "no continue-on-error",
    ),
    (
        "one-file branch turned green",
        '" >&2\n            exit 1\n',
        '" >&2\n            exit 0\n',
        "golden job",
    ),
    (
        "record call added",
        MAIN_COPY_LINE,
        MAIN_COPY_LINE + '\n            python3 -I scripts/container_policy.py record container "$tmp/x.json"',
        "no record call",
    ),
    (
        "check.sh added to container",
        "      - name: live tests\n",
        "      - run: sh scripts/check.sh\n      - name: live tests\n",
        "no check.sh or leakcheck in container",
    ),
    (
        "job env added",
        "    timeout-minutes: 30\n    steps:\n",
        "    timeout-minutes: 30\n    env:\n      X: y\n    steps:\n",
        "no env in container",
    ),
    (
        "workflow env BASH_ENV after permissions",
        "permissions:\n  contents: read\n",
        "permissions:\n  contents: read\nenv:\n  BASH_ENV: /tmp/evil\n",
        "no workflow-level env or defaults",
    ),
    (
        "workflow env before on",
        "name: ci\n",
        "name: ci\nenv:\n  BASH_ENV: /tmp/evil\n",
        "no workflow-level env or defaults",
    ),
    (
        "workflow defaults shell",
        "permissions:\n  contents: read\n",
        "permissions:\n  contents: read\ndefaults:\n  run:\n    shell: sh\n",
        "no workflow-level env or defaults",
    ),
    *[
        (
            f"workflow {key} with a quoted key ({quote})",
            "permissions:\n  contents: read\n",
            f"permissions:\n  contents: read\n{quote}{key}{quote}:\n  X: y\n",
            "no workflow-level env or defaults",
        )
        for key in ("env", "defaults")
        for quote in ('"', "'")
    ],
    (
        "secret in container",
        "        shell: bash\n",
        "        shell: bash\n        env:\n          K: ${{ secrets.K }}\n",
        "no secrets in container",
    ),
    (
        "bootstrap fallback re-added",
        ELSE_LINE,
        BOOTSTRAP_BRANCH + ELSE_LINE,
        "golden job",
    ),
    (
        "replace-objects export removed",
        EXPORT_LINE,
        "",
        "replace objects off by export",
    ),
    (
        "replace-objects export after the first git call",
        EXPORT_LINE + REV_PARSE_LINE,
        REV_PARSE_LINE + EXPORT_LINE,
        "replace objects off by export",
    ),
    (
        "replace-objects as step env",
        "        shell: bash\n",
        '        shell: bash\n        env:\n          GIT_NO_REPLACE_OBJECTS: "1"\n',
        "no env in container",
    ),
    (
        "replace-objects as step env, export kept",
        "        shell: bash\n",
        '        shell: bash\n        env:\n          GIT_NO_REPLACE_OBJECTS: "1"\n',
        "replace objects off by export",
    ),
    ("name-only listing (no mode check)", LS_TREE_FORMAT, "--name-only", "golden job"),
    (
        "timeout changed",
        "    timeout-minutes: 30\n    steps:\n",
        "    timeout-minutes: 90\n    steps:\n",
        "golden job",
    ),
    (
        "pipefail removed",
        "          set -o pipefail\n" + EXPORT_LINE,
        EXPORT_LINE,
        "golden job",
    ),
    ("schedule removed", CRON, "", "daily schedule"),
    ("live step dropped", "      - name: live tests\n        run: /bin/sh tests/live/run.sh", "", "golden job"),
    (
        "permissions widened",
        "permissions:\n  contents: read\n",
        "permissions:\n  contents: write\n",
        "permissions contents read",
    ),
]


@pytest.mark.parametrize(("label", "old", "new", "pin"), MUTANTS, ids=[m[0] for m in MUTANTS])
def test_null_control_each_mutation_turns_its_pin_red(label, old, new, pin):
    assert split_temp(CI)[0].count(old) == 1, label
    mutated = CI.replace(old, new, 1)
    assert pin in failed_pins(mutated)


def test_the_job_level_env_of_check_is_not_a_workflow_level_env():
    # the existing `check` job has an indented `env:`; the pin must not trip on it (or the pin would be dead weight)
    assert "\n    env:\n" in CI
    assert "no workflow-level env or defaults" not in failed_pins(CI)


def test_null_control_another_job_is_red():
    assert "the jobs" in failed_pins(split_temp(CI)[0] + "\n  other:\n    runs-on: x\n    steps:\n      - run: hi\n")


def test_null_control_pre_0h_ci_yml_fails_the_pins():
    pre = split_temp(CI)[0].split(JOB_HEAD)[0].replace(CRON, "") + "\n"
    bad = failed_pins(pre)
    assert {"golden job", "the jobs", "daily schedule"} <= bad


# ---- TEMPORARY (task 2b) -----------------------------------------------------------------------------------


def temp_step_absent(text: str) -> bool:
    return "TEMP-record-0h" not in text and "upload-artifact" not in text and TEMP_MARKER not in text


def test_null_control_temp_step_detector_sees_the_step():
    present = split_temp(CI)[0] + f"\n{TEMP_MARKER}\n      - name: TEMP-record-0h\n"
    assert not temp_step_absent(present)
    assert not temp_step_absent(split_temp(CI)[0] + "\n      - uses: actions/upload-artifact@x\n")
    assert temp_step_absent(split_temp(CI)[0] + "\n")


def test_no_temp_record_step_and_no_upload_artifact():
    assert temp_step_absent(CI)


# ---- behaviour: the real run block of the main-copy step ----------------------------------------------------

GENV = {
    **{k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "PYTHON"))},
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
}


def main_copy_script(text: str) -> str:
    lines = container_job(text).splitlines()
    start = lines.index("        run: |", lines.index("      - name: container check (main's copy)"))
    end = lines.index("      - name: live tests")
    return "\n".join(ln[10:] for ln in lines[start + 1 : end]) + "\n"


def git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(cwd), *args]
    return subprocess.run(  # noqa: S603
        cmd, check=True, capture_output=True, text=True, timeout=30, env=GENV
    ).stdout.strip()


def make_repo(
    tmp_path: Path, on_main: set[str], *, origin_main: bool = True, kinds: dict[str, str] | None = None
) -> Path:
    """A repo whose refs/remotes/origin/main holds `on_main` (scripts printing MAIN); the work tree has PR copies
    (printing PR) of both files. `kinds` turns a name on main into a non-regular entry or an executable file:
    "symlink" (120000), "dir" (040000), "submodule" (160000) or "exec" (100755)."""
    kinds = kinds or {}
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / "README").write_text("x\n")
    for name in on_main:
        path = repo / "scripts" / name
        body = 'echo "MAIN $1 $2"\n' if name.endswith(".sh") else "# main policy\n"
        kind = kinds.get(name)
        if kind == "symlink":
            path.symlink_to("../README")
        elif kind == "dir":
            path.mkdir()
            (path / "inner").write_text(body)
        else:
            path.write_text(body)
            if kind == "exec":
                path.chmod(0o755)
    git(repo, "add", "-A")
    for name, kind in kinds.items():
        if kind == "submodule":
            git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},scripts/{name}")
    git(repo, "commit", "-q", "-m", "base")
    if origin_main:
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    for name in ("container_check.sh", "container_policy.py"):
        path = repo / "scripts" / name
        if path.is_symlink() or path.is_dir():
            continue
        path.write_text('echo "PR $1 $2"\n' if name.endswith(".sh") else "# pr policy\n")
    return repo


def run_block(script: str, repo: Path) -> tuple[int, str, str]:
    env = {**GENV, "GITHUB_WORKSPACE": str(repo), "TMPDIR": str(repo.parent)}
    done = subprocess.run(  # noqa: S603
        [
            "/bin/bash",
            "--noprofile",
            "--norc",
            "-eo",
            "pipefail",
            "-c",
            script,
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode, done.stdout, done.stderr


BOTH = {"container_check.sh", "container_policy.py"}
NOT_REGULAR_MSG = "container_check: both container_check.sh and container_policy.py must be regular files on main\n"


def ran_mains_copy(out: str, repo: Path) -> bool:
    """The sha of origin/main, then one line of main's script with a policy file outside the work tree. The random name
    of the temp folder may hold any letters, also "PR"."""
    folder = re.escape(str(repo))
    line = rf"MAIN {folder} (?!{folder}/)/\S+/container_policy\.py"
    return re.fullmatch(rf"{git(repo, 'rev-parse', 'refs/remotes/origin/main')}\n{line}\n", out) is not None


@pytest.mark.timeout(90)
@pytest.mark.parametrize("name", [None, "tmp.LD7nbzPRM9"], ids=["random", "PR in the name"])
def test_block_runs_mains_copy_when_both_files_are_on_main(tmp_path, name):
    repo = make_repo(tmp_path, BOTH)
    fixed = f"mktemp() {{ mkdir '{tmp_path / name}' && echo '{tmp_path / name}'; }}\n" if name else ""
    rc, out, _ = run_block(fixed + main_copy_script(CI), repo)
    assert rc == 0
    assert ran_mains_copy(out, repo)
    assert name is None or name in out


@pytest.mark.timeout(90)
@pytest.mark.parametrize("name", ["container_check.sh", "container_policy.py"])
def test_null_control_a_copy_of_the_pr_is_not_mains_copy(tmp_path, name):
    old = '/bin/sh "$tmp/container_check.sh" "$GITHUB_WORKSPACE" "$tmp/container_policy.py"'
    script = main_copy_script(CI)
    assert script.count(old) == 1
    repo = make_repo(tmp_path, BOTH)
    rc, out, _ = run_block(script.replace(old, old.replace(f"$tmp/{name}", f"$GITHUB_WORKSPACE/scripts/{name}")), repo)
    assert rc == 0
    assert not ran_mains_copy(out, repo)


@pytest.mark.timeout(90)
@pytest.mark.parametrize("on_main", [set(), {"container_check.sh"}, {"container_policy.py"}], ids=["none", "sh", "py"])
def test_block_is_red_unless_both_files_are_on_main(tmp_path, on_main):
    """No fallback to the PR copy: an empty listing (a PR that deletes both files) is red like a one-file listing."""
    repo = make_repo(tmp_path, on_main)
    rc, out, err = run_block(main_copy_script(CI), repo)
    assert rc == 1
    assert len(out.splitlines()) == 1  # only the rev-parse sha; no MAIN or PR script ran
    assert err == NOT_REGULAR_MSG


@pytest.mark.timeout(90)
def test_null_control_a_bootstrap_fallback_runs_the_pr_copy_on_an_empty_listing(tmp_path):
    assert CI.count(ELSE_LINE) == 1
    script = main_copy_script(CI.replace(ELSE_LINE, BOOTSTRAP_BRANCH + ELSE_LINE))
    assert script != main_copy_script(CI)
    repo = make_repo(tmp_path, set())
    rc, out, _ = run_block(script, repo)
    assert rc == 0
    assert out.splitlines()[-1] == f"PR {repo} scripts/container_policy.py"
    assert run_block(main_copy_script(CI), repo)[0] == 1


@pytest.mark.timeout(90)
def test_block_is_red_without_origin_main(tmp_path):
    repo = make_repo(tmp_path, BOTH, origin_main=False)
    rc, out, _ = run_block(main_copy_script(CI), repo)
    assert rc != 0
    assert out == ""


@pytest.mark.timeout(90)
def test_null_control_a_green_one_file_branch_differs_in_behaviour(tmp_path):
    script = main_copy_script(CI).replace("exit 1", "exit 0")
    assert script != main_copy_script(CI)
    repo = make_repo(tmp_path, {"container_check.sh"})
    assert run_block(script, repo)[0] == 0
    assert run_block(main_copy_script(CI), repo)[0] == 1


@pytest.mark.timeout(90)
def test_null_control_a_short_ref_follows_a_tag(tmp_path):
    """A tag `origin/main` holding stand-ins would win over a short ref; the full ref ignores it."""
    repo = make_repo(tmp_path, BOTH)
    (repo / "scripts" / "container_check.sh").write_text('echo "PR $1 $2"\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "pr copy")
    git(repo, "tag", "-f", "origin/main", "HEAD")
    rc, out, _ = run_block(main_copy_script(CI), repo)
    assert (rc, out.splitlines()[-1].startswith("MAIN ")) == (0, True)
    short = main_copy_script(CI).replace("refs/remotes/origin/main", "origin/main")
    rc, out, _ = run_block(short, repo)
    assert (rc, out.splitlines()[-1].startswith("PR ")) == (0, True)


# ---- row 3: the mode of the ls-tree entries -------------------------------------------------------------------

# a symlink blob holds its target text; as a script that text prints a marker, so a mode-blind block shows itself
SYMLINK_TARGET = "echo SYMLINK $1 $2"
NAME_ONLY_LISTING = (
    "listing=$(git -c core.fsmonitor=false ls-tree --name-only refs/remotes/origin/main -- "
    "scripts/container_check.sh scripts/container_policy.py)"
)
NAME_ONLY_BOTH = "both=$'scripts/container_check.sh\\nscripts/container_policy.py'"


def name_only_block(text: str) -> str:
    """The block as it was before row 3: names only, no mode."""
    script = main_copy_script(text)
    lines = script.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith("listing="))
    assert lines[at + 1].startswith("both=")
    lines[at : at + 2] = [NAME_ONLY_LISTING, NAME_ONLY_BOTH]
    return "\n".join(lines) + "\n"


def make_symlink_repo(tmp_path: Path, name: str) -> Path:
    repo = make_repo(tmp_path, BOTH, kinds={name: "symlink"})
    link = repo / "scripts" / name
    assert link.is_symlink()
    link.unlink()
    link.symlink_to(SYMLINK_TARGET)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "link target")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


@pytest.mark.timeout(90)
@pytest.mark.parametrize(
    "kinds",
    [
        {"container_check.sh": "exec"},
        {"container_policy.py": "exec"},
        {"container_check.sh": "exec", "container_policy.py": "exec"},
    ],
    ids=["sh-100755", "py-100755", "both-100755"],
)
def test_block_accepts_mode_100755_as_well_as_100644(tmp_path, kinds):
    repo = make_repo(tmp_path, BOTH, kinds=kinds)
    rc, out, _ = run_block(main_copy_script(CI), repo)
    assert rc == 0
    assert out.splitlines()[-1].startswith(f"MAIN {repo} ")


@pytest.mark.timeout(90)
@pytest.mark.parametrize("kind", ["symlink", "dir", "submodule"])
@pytest.mark.parametrize("name", ["container_check.sh", "container_policy.py"])
def test_block_is_red_for_a_non_regular_entry_under_either_name(tmp_path, name, kind):
    repo = make_repo(tmp_path, BOTH, kinds={name: kind})
    entry = git(repo, "ls-tree", "refs/remotes/origin/main", "--", f"scripts/{name}")
    assert entry.split()[0] == {"symlink": "120000", "dir": "040000", "submodule": "160000"}[kind]
    rc, out, err = run_block(main_copy_script(CI), repo)
    assert rc == 1
    assert len(out.splitlines()) == 1  # only the rev-parse sha; nothing from main's or the PR's files ran
    assert err == NOT_REGULAR_MSG


@pytest.mark.timeout(90)
@pytest.mark.parametrize("kind", ["symlink", "dir", "submodule"])
def test_block_is_red_for_a_non_regular_entry_next_to_a_missing_file(tmp_path, kind):
    repo = make_repo(tmp_path, {"container_check.sh"}, kinds={"container_check.sh": kind})
    rc, out, err = run_block(main_copy_script(CI), repo)
    assert (rc, len(out.splitlines()), err) == (1, 1, NOT_REGULAR_MSG)


@pytest.mark.timeout(90)
@pytest.mark.parametrize("name", ["container_check.sh", "container_policy.py"])
def test_null_control_a_name_only_listing_accepts_a_symlink(tmp_path, name):
    repo = make_symlink_repo(tmp_path, name)
    mutant = name_only_block(CI)
    assert mutant != main_copy_script(CI)
    rc, out, err = run_block(mutant, repo)
    assert rc == 0, err
    if name == "container_check.sh":
        assert out.splitlines()[-1].startswith("SYMLINK ")
    assert err != NOT_REGULAR_MSG
    assert run_block(main_copy_script(CI), repo)[0] == 1


@pytest.mark.timeout(90)
def test_null_control_the_name_only_block_still_passes_two_regular_files(tmp_path):
    """The mutant builder is sound: on a fixture of two regular files it behaves like the real block."""
    repo = make_repo(tmp_path, BOTH)
    rc, out, _ = run_block(name_only_block(CI), repo)
    assert (rc, out.splitlines()[-1].startswith("MAIN ")) == (0, True)


# ---- row 2: a planted refs/replace entry ---------------------------------------------------------------------


def plant_replace(repo: Path, name: str) -> None:
    """refs/replace entry that swaps main's blob of scripts/<name> for a script printing REPLACED."""
    fake = repo.parent / "fake_blob"
    fake.write_text('echo "REPLACED $1 $2"\n')
    old = git(repo, "rev-parse", f"refs/remotes/origin/main:scripts/{name}")
    new = git(repo, "hash-object", "-w", str(fake))
    git(repo, "replace", old, new)
    assert git(repo, "for-each-ref", "refs/replace").count("refs/replace/") == 1


@pytest.mark.timeout(90)
def test_block_ignores_a_planted_replace_ref(tmp_path):
    repo = make_repo(tmp_path, BOTH)
    plant_replace(repo, "container_check.sh")
    rc, out, _ = run_block(main_copy_script(CI), repo)
    assert rc == 0
    assert out.splitlines()[-1].startswith("MAIN ")
    assert "REPLACED" not in out


@pytest.mark.timeout(90)
def test_null_control_without_the_variable_the_planted_replace_runs(tmp_path):
    assert CI.count(EXPORT_LINE) == 1
    script = main_copy_script(CI.replace(EXPORT_LINE, ""))
    assert script != main_copy_script(CI)
    repo = make_repo(tmp_path, BOTH)
    plant_replace(repo, "container_check.sh")
    rc, out, _ = run_block(script, repo)
    assert rc == 0
    assert out.splitlines()[-1].startswith("REPLACED ")
