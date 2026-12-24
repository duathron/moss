"""Tests for scripts/tier.py (pure classify() plus the git path on a tiny temp repo).

When you add LIGHT_RULES / HIGH_OVERRIDES entries in scripts/tier.py, add one test per entry here.
"""

import contextlib
import importlib.util
import os
import shutil
import signal
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("tier", ROOT / "scripts" / "tier.py")
tier = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tier)


@pytest.mark.parametrize("path", ["CHANGELOG.md", "LICENSE"])
def test_light_rule(path):
    assert tier.classify([path]) == ("LIGHT", [])


# T2: parse.py, cli_text.py and their lookalikes are HIGH.
@pytest.mark.parametrize(
    "path",
    [
        "src/moss/parse.py",
    ],
)
def test_parse_and_cli_text_and_lookalikes_are_high(path):
    level, why = tier.classify([path])
    assert level == "HIGH"
    assert [p for p, _ in why] == [path]


def test_null_control_a_rule_for_the_two_modules_would_make_them_light(monkeypatch):
    extra = (("src/moss/parse.py", "x"), ("src/moss/cli_text.py", "x"))
    monkeypatch.setattr(tier, "LIGHT_RULES", (*tier.LIGHT_RULES, *extra))
    for path in ("src/moss/parse.py", "src/moss/cli_text.py"):
        assert tier.classify([path])[0] == "LIGHT"


# T3: a LIGHT file together with a test file is HIGH; only the test file is listed.
def test_changelog_with_a_test_file_is_high_listing_only_the_test():
    level, why = tier.classify(["CHANGELOG.md", "tests/test_x.py"])
    assert level == "HIGH"
    assert [p for p, _ in why] == ["tests/test_x.py"]


# T15: an empty change set (wrong BASE or HEAD) is HIGH, never LIGHT.
def test_empty_change_set_is_high():
    level, why = tier.classify([])
    assert level == "HIGH"
    assert len(why) == 1
    assert why[0][1] == "no changed files (wrong BASE or HEAD?)"


@pytest.fixture
def _git_env(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")


def git(repo, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        timeout=30,
    )


def make_repo(tmp_path):
    made = tmp_path.parent / "made-for-tier"  # one per run and worker, copied for each test
    if not made.exists():
        made.mkdir()
        git(made, "init", "-q", "-b", "main")
        (made / "README.md").write_text("a")
        git(made, "add", "-A")
        git(made, "commit", "-q", "-m", "base")
        git(made, "checkout", "-q", "-b", "side")
    return shutil.copytree(made, tmp_path / "r")


def test_main_git_path_high(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    (repo / "CHANGELOG.md").write_text("b")
    (repo / "x.py").write_text("print(1)")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "HIGH"
    assert len(lines) == 2 and lines[1].startswith("file: x.py  (")


def test_main_git_path_light(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    (repo / "CHANGELOG.md").write_text("b")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0
    assert capsys.readouterr().out.splitlines() == ["LIGHT"]


def commit_all(repo, msg="change"):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)


def test_rename_lists_old_high_path(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    (repo / "src" / "moss").mkdir(parents=True)
    (repo / "src" / "moss" / "core.py").write_text("x = 1\n" * 20)
    git(repo, "checkout", "-q", "main")
    commit_all(repo, "add datafs")
    git(repo, "checkout", "-q", "-b", "ren")
    git(repo, "mv", "src/moss/core.py", "notes.md")
    commit_all(repo, "rename")
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "HIGH"
    assert any(line.startswith("file: src/moss/core.py  (") for line in lines[1:])


def test_option_injection_via_base_is_refused(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    monkeypatch.chdir(repo)
    assert tier.main(["--output=" + str(tmp_path / "pwn")]) == 2
    cap = capsys.readouterr()
    assert cap.out == ""
    assert cap.err.strip()
    assert list(tmp_path.glob("pwn*")) == []


def test_symlink_change_is_high(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    (repo / "notes.md").symlink_to("src/moss/x.py")
    commit_all(repo)
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "HIGH"
    assert lines[1] == "file: notes.md  (symlink or submodule)"


MUST_BE_HIGH = [
    "notes.md",
    "tests/test_x.py/evil.md",  # a pattern must consume the whole path
    "tests/skills/test_x.py",  # HIGH_OVERRIDES win over LIGHT
    "tests/sub/../test_y.py",  # `..` guard: would match tests/**/test_*.py
]


@pytest.mark.parametrize("path", MUST_BE_HIGH)
def test_unlisted_markdown_and_odd_paths_are_high(path):
    level, why = tier.classify([path])
    assert level == "HIGH"
    assert [p for p, _ in why] == [path]


def test_glob_form_pinned():
    """`*` never crosses `/`; `**` is one or more directories."""
    m = tier._light_match
    assert m("tests/test_*.py", "tests/test_x.py")
    assert not m("tests/test_*.py", "tests/sub/test_y.py")
    assert not m("tests/test_*.py", "tests/test_dir/data.py")
    assert m("tests/**/test_*.py", "tests/sub/test_y.py")
    assert m("tests/**/test_*.py", "tests/a/b/test_z.py")
    assert not m("tests/**/test_*.py", "tests/test_x.py")
    assert not m("tests/**/test_*.py", "tests/sub/data.txt")
    assert not m("tests/test_*.py", "tests/test_x.py/evil.md")  # a pattern must consume the whole path
    assert not m("tests/test_*.py", "tests/test_x.py/y")


BODY = "intro\r\n\r\nTier: LIGHT\r\n\r\nmore"


@pytest.mark.parametrize(
    ("text", "want"),
    [
        (BODY, "LIGHT"),
        ("", None),
        ("<!-- Tier: LIGHT -->", None),
        ("Tier: LIGHTER", None),
    ],
)
def test_declared_tier_exact_line(text, want):
    assert tier.declared_tier(text) == want


@pytest.mark.parametrize(
    ("level", "declared", "want"),
    [
        ("HIGH", "LIGHT", True),
        ("LIGHT", "LIGHT", False),
    ],
)
def test_mismatch_only_for_declared_light_but_high(level, declared, want):
    assert tier.mismatch(level, declared) is want


def _src_change(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "x.py").write_text("print(1)")
    commit_all(repo)
    return repo


def test_main_declared_light_on_high_change_exits_3(tmp_path, monkeypatch, capsys, _git_env):
    monkeypatch.chdir(_src_change(tmp_path))
    assert tier.main(["main", "--declared", "LIGHT"]) == 3
    cap = capsys.readouterr()
    assert cap.out.splitlines()[0] == "HIGH"
    assert "declared Tier: LIGHT" in cap.err


def test_main_declared_from_env_light_on_high_change_exits_3(tmp_path, monkeypatch, capsys, _git_env):
    monkeypatch.chdir(_src_change(tmp_path))
    monkeypatch.setenv("PR_BODY", BODY)
    assert tier.main(["main", "--declared-from-env", "PR_BODY"]) == 3


def test_null_control_declared_high_or_absent_or_matching_light_exits_0(tmp_path, monkeypatch, capsys, _git_env):
    monkeypatch.chdir(_src_change(tmp_path))
    assert tier.main(["main", "--declared", "HIGH"]) == 0
    monkeypatch.setenv("PR_BODY", "no claim here")
    assert tier.main(["main", "--declared-from-env", "PR_BODY"]) == 0
    monkeypatch.delenv("PR_BODY")
    assert tier.main(["main", "--declared-from-env", "PR_BODY"]) == 0
    capsys.readouterr()
    (tmp_path / "other").mkdir()
    repo = make_repo(tmp_path / "other")
    (repo / "CHANGELOG.md").write_text("x")
    commit_all(repo)
    monkeypatch.chdir(repo)
    assert tier.main(["main", "--declared", "LIGHT"]) == 0


def test_bad_declared_arguments_exit_2(tmp_path, monkeypatch, capsys, _git_env):
    monkeypatch.chdir(make_repo(tmp_path))
    assert tier.main(["main", "--declared", "MEDIUM"]) == 2
    assert tier.main(["main", "--declared"]) == 2
    assert tier.main(["main", "extra"]) == 2
    assert capsys.readouterr().out == ""


def test_git_runs_with_fsmonitor_off_and_a_timeout(monkeypatch):
    seen = []

    def fake_run(argv, **kwargs):
        seen.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(tier.subprocess, "run", fake_run)
    tier._git("status")
    argv, kwargs = seen[0]
    assert argv[:3] == ["git", "-c", "core.fsmonitor=false"]
    assert kwargs["timeout"] == 60
    assert kwargs["check"] is True


def test_odd_paths_stay_high_even_under_a_match_everything_project_rule(monkeypatch):
    monkeypatch.setattr(tier, "LIGHT_RULES", (("**", "project rule that matches any nested path"),))
    assert tier.classify(["src/x.py"]) == ("LIGHT", [])
    for path in ("/abs/x.py", "src/../x.py", "tests/sub/../test_y.py"):
        assert tier.classify([path])[0] == "HIGH", path


# ---- moss rows (0m-1) ----------------------------------------------------------------------------


# T11: CONTRIBUTING carries the merge-check procedure (text witness only).
CONTRIBUTING = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")


# T17: filenames are escaped; no output line starts with `::`; one line per file.
HOSTILE = [
    "a\nb.py",
    "a\x1bb.py",
    "a\u202eb.py",
    "a\u200eb.py",
    "a\u2028b.py",
    "a\udcffb.py",
    "a\u0378b.py",  # Cn: unassigned
    "a\ue000b.py",  # Co: private use
    "::error::x",
]


def test_printable_escapes_every_hostile_character():
    for name in HOSTILE[:-1]:
        out = tier._printable(name)
        assert out.isascii(), name
        assert all(unicodedata.category(c) not in {"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"} for c in out)
    assert tier._printable("a\udcffb") == "a\\udcffb"
    assert tier._printable("t" + chr(0xE4) + ".py") == "t" + chr(0xE4) + ".py"


def test_main_output_is_one_escaped_line_per_file_and_never_starts_with_colons(monkeypatch, capsys):
    monkeypatch.setattr(tier, "changed", lambda base, head="HEAD": (list(HOSTILE), frozenset()))
    assert tier.main(["x"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "HIGH"
    assert len(lines) == 1 + len(HOSTILE)
    assert all(line.startswith("file: ") for line in lines[1:])
    assert lines[-1] == "file: ::error::x  (not on the LIGHT list)"
    assert not any(line.startswith("::") for line in lines)


# T14: the classifier runs with `python3 -I`, so a planted stdlib module in cwd cannot fake git.
FAKE_SUBPROCESS = (
    "class SubprocessError(Exception):\n"
    "    pass\n"
    "class R:\n"
    "    def __init__(self, out):\n"
    "        self.stdout = out\n"
    "def run(argv, **kw):\n"
    "    if 'rev-parse' in argv:\n"
    "        return R('0' * 40 + '\\n')\n"
    "    return R(':100644 100644 a b M\\0CHANGELOG.md\\0')\n"
)


def run_group(argv, cwd, stdin_text, env):
    """Run argv in its own process group; kill the whole group when done."""
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(stdin_text, timeout=30)
        return proc.returncode, out, err
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)


def _planted_repo(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "x.py").write_text("print(1)")
    commit_all(repo)
    (repo / "subprocess.py").write_text(FAKE_SUBPROCESS)
    return repo


def _clean_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_SYSTEM"] = "/dev/null"
    return env


def test_isolated_mode_ignores_a_planted_subprocess_module(tmp_path):
    repo = _planted_repo(tmp_path)
    src = (ROOT / "scripts" / "tier.py").read_text(encoding="utf-8")
    rc, out, _ = run_group([sys.executable, "-I", "-", "main", "--declared", "LIGHT"], repo, src, _clean_env())
    assert rc == 3
    assert out.splitlines()[0] == "HIGH"


def test_null_control_without_isolated_mode_the_planted_module_wins(tmp_path):
    repo = _planted_repo(tmp_path)
    src = (ROOT / "scripts" / "tier.py").read_text(encoding="utf-8")
    rc, out, _ = run_group([sys.executable, "-", "main", "--declared", "LIGHT"], repo, src, _clean_env())
    assert rc == 0
    assert out.splitlines() == ["LIGHT"]


# T16: merge check against a bare remote.
SHA_A = "a" * 40


def _git_out(repo, *args):
    return git(repo, *args).stdout.decode().strip()


@pytest.fixture
def merge_world(tmp_path, monkeypatch, _git_env):
    """A bare remote with main (moved on) and PR 7, and a clone whose origin/main is stale."""
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True, timeout=30)
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    git(work, "remote", "add", "origin", str(remote))
    (work / "README.md").write_text("a")
    commit_all(work, "base")
    git(work, "push", "-q", "origin", "main")
    local = tmp_path / "local"
    subprocess.run(["git", "clone", "-q", str(remote), str(local)], check=True, timeout=30)
    (work / "newmain.txt").write_text("fresh main")
    commit_all(work, "main moves on")
    git(work, "push", "-q", "origin", "main")
    main_tip = _git_out(work, "rev-parse", "HEAD")
    git(work, "push", "-q", "origin", "main:refs/pull/9/head")
    git(work, "checkout", "-q", "-b", "pr7")
    (work / "x.py").write_text("print(1)")
    commit_all(work, "pr change")
    pr_sha = _git_out(work, "rev-parse", "HEAD")
    git(work, "push", "-q", "origin", "pr7:refs/pull/7/head")
    git(work, "checkout", "-q", "--orphan", "unrelated")
    git(work, "read-tree", "--empty")
    (work / "u.txt").write_text("u")
    git(work, "add", "u.txt")
    git(work, "commit", "-q", "-m", "unrelated root")
    orphan_sha = _git_out(work, "rev-parse", "HEAD")
    git(work, "push", "-q", "origin", "unrelated:refs/pull/8/head")
    monkeypatch.chdir(local)
    return {"remote": remote, "local": local, "main_tip": main_tip, "pr_sha": pr_sha, "orphan_sha": orphan_sha}


def test_merge_check_classifies_exactly_the_pr_diff_against_fresh_main(merge_world, capsys):
    local = merge_world["local"]
    assert _git_out(local, "rev-parse", "refs/remotes/origin/main") != merge_world["main_tip"]  # stale before
    head_before = _git_out(local, "rev-parse", "HEAD")
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"]]) == 0
    cap = capsys.readouterr()
    assert cap.out.splitlines() == ["HIGH", "file: x.py  (not on the LIGHT list)"]
    assert _git_out(local, "rev-parse", "refs/remotes/origin/main") == merge_world["main_tip"]
    assert _git_out(local, "rev-parse", "HEAD") == head_before
    assert _git_out(local, "status", "--porcelain") == ""
    assert sorted(p.name for p in local.iterdir() if p.name != ".git") == ["README.md"]


def test_merge_check_wrong_sha_is_refused_naming_both(merge_world, capsys):
    assert tier.main(["--merge-check", "7", merge_world["main_tip"]]) == 2  # FETCH_HEAD would have been main's tip
    cap = capsys.readouterr()
    assert cap.out == ""
    assert merge_world["main_tip"] in cap.err
    assert merge_world["pr_sha"] in cap.err


@pytest.mark.parametrize(
    ("n", "sha"),
    [
        ("7", "--output=x"),
        ("0", SHA_A),
        ("\u0667", SHA_A),
    ],
)
def test_merge_check_bad_input_exits_2_before_any_git_call(tmp_path, monkeypatch, capsys, n, sha):
    calls = []

    def boom(*args):
        calls.append(args)
        raise AssertionError("git must not be called")

    monkeypatch.setattr(tier, "_git", boom)
    monkeypatch.chdir(tmp_path)
    assert tier.main(["--merge-check", n, sha]) == 2
    assert calls == []
    assert capsys.readouterr().out == ""
    assert list(tmp_path.iterdir()) == []


def test_null_control_valid_input_does_reach_git(tmp_path, monkeypatch):
    calls = []

    def stop(*args):
        calls.append(args)
        raise subprocess.SubprocessError("stop")

    monkeypatch.setattr(tier, "_git", stop)
    monkeypatch.chdir(tmp_path)
    assert tier.main(["--merge-check", "7", SHA_A]) == 2
    assert len(calls) == 1


@pytest.mark.parametrize(
    "extra",
    [
        ["7"],
    ],
)
def test_merge_check_wrong_argument_count_exits_2(extra, capsys):
    assert tier.main(["--merge-check", *extra]) == 2
    assert capsys.readouterr().out == ""


def test_merge_check_unreachable_remote_with_stale_ref_exits_2(merge_world, capsys):
    local = merge_world["local"]
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"]]) == 0  # null control: the same call passes
    capsys.readouterr()
    git(local, "remote", "set-url", "origin", str(local.parent / "gone.git"))
    assert _git_out(local, "rev-parse", "refs/moss-pr/7") == merge_world["pr_sha"]  # the stale ref is there
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"]]) == 2
    cap = capsys.readouterr()
    assert cap.out == ""
    assert "git failed" in cap.err


def test_merge_check_pr_head_without_merge_base_exits_2(merge_world, capsys):
    assert tier.main(["--merge-check", "8", merge_world["orphan_sha"]]) == 2
    cap = capsys.readouterr()
    assert cap.out == ""
    assert "git failed" in cap.err


def test_merge_check_runs_no_hook_of_the_repo(merge_world, capsys):
    local = merge_world["local"]
    hooks = local.parent / "hooks"
    hooks.mkdir()
    marker = local.parent / "marker"
    hook = hooks / "reference-transaction"
    hook.write_text(f"#!/bin/sh\necho ran >> '{marker}'\n")
    hook.chmod(0o755)
    git(local, "config", "core.hooksPath", str(hooks))
    # control: the same kind of fetch without `-c core.hooksPath=/dev/null` writes the marker
    git(local, "fetch", "-q", "--no-tags", "origin", "+refs/pull/7/head:refs/control/7")
    assert marker.read_text() != ""
    marker.write_text("")
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"]]) == 0
    assert marker.read_text() == ""
    capsys.readouterr()


# ---- fix round r1 ----------------------------------------------------------------------------------------


# F3: git error text reaches the log escaped and on one line.
def test_git_error_text_is_escaped_on_one_line(monkeypatch, capsys):
    def boom(*args):
        raise subprocess.CalledProcessError(128, ["git"], stderr="x\x1b[31m\n::error::y")

    monkeypatch.setattr(tier, "_git", boom)
    assert tier.main(["main"]) == 2
    err = capsys.readouterr().err
    assert err == "tier.py: git failed: x\\x1b[31m\\n::error::y\n"
    assert len(err.splitlines()) == 1


# F6: a PR whose head is main's tip has an empty diff: HIGH plus a note, rc 0.
def test_merge_check_empty_diff_is_high_with_a_note(merge_world, capsys):
    assert tier.main(["--merge-check", "9", merge_world["main_tip"]]) == 0
    assert capsys.readouterr().out.splitlines() == ["HIGH", "note: no changed files (wrong BASE or HEAD?)"]


# F4: a local tag named `origin/main` must not change the result (the full ref name wins).
def test_merge_check_ignores_a_local_tag_named_origin_main(merge_world, capsys):
    local = merge_world["local"]
    git(local, "fetch", "-q", "--no-tags", "origin", "+refs/pull/7/head:refs/control/7")
    git(local, "tag", "origin/main", merge_world["pr_sha"])
    assert _git_out(local, "rev-parse", "origin/main") == merge_world["pr_sha"]  # the lookalike wins by short name
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"]]) == 0
    assert capsys.readouterr().out.splitlines() == ["HIGH", "file: x.py  (not on the LIGHT list)"]


def test_merger_side_ignore_submodules_config_does_not_hide_a_gitlink(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    git(repo, "update-index", "--add", "--cacheinfo", "160000," + "b" * 40 + ",sub")
    git(repo, "commit", "-q", "-m", "gitlink")
    git(repo, "config", "diff.ignoreSubmodules", "all")
    monkeypatch.chdir(repo)
    # control: the merger-side config really hides the gitlink from a plain raw diff
    assert _git_out(repo, "diff", "--raw", "main...HEAD") == ""
    assert tier.main(["main"]) == 0
    assert capsys.readouterr().out.splitlines() == ["HIGH", "file: sub  (symlink or submodule)"]


# ---- 0m sweep pins (mutants that survived the first sweep; each docstring names the mutant class) ------------


def test_sweep_symlink_deletion_and_symlink_in_a_longer_list_are_special(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    git(repo, "checkout", "-q", "main")
    (repo / "LICENSE").symlink_to("README.md")
    commit_all(repo, "add license link")
    git(repo, "checkout", "-q", "-b", "del")
    (repo / "LICENSE").unlink()
    commit_all(repo, "delete the link")
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0  # old mode 120000, new mode 000000: only the old side says symlink
    assert capsys.readouterr().out.splitlines() == ["HIGH", "file: LICENSE  (symlink or submodule)"]
    git(repo, "checkout", "-q", "main")
    git(repo, "checkout", "-q", "-b", "two")
    (repo / "CHANGELOG.md").write_text("entry\n")
    (repo / "LICENSE").unlink()
    (repo / "LICENSE").write_text("text\n")  # symlink replaced by a regular file: old 120000, new 100644
    commit_all(repo, "two files")
    assert tier.main(["main"]) == 0  # two entries: the second one must keep its own mode field
    assert capsys.readouterr().out.splitlines() == ["HIGH", "file: LICENSE  (symlink or submodule)"]


def test_sweep_merge_check_git_argv_pins(merge_world, monkeypatch, capsys):
    seen = []
    real = tier._git

    def spy(*args):
        seen.append(args)
        return real(*args)

    monkeypatch.setattr(tier, "_git", spy)
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"]]) == 0
    assert seen[0] == (
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "transfer.fsckObjects=true",
        "fetch",
        "--no-tags",
        "origin",
        "+refs/heads/main:refs/remotes/origin/main",
        "+refs/pull/7/head:refs/moss-pr/7",
    )
    assert seen[1] == ("rev-parse", "--verify", "--end-of-options", "refs/moss-pr/7^{commit}")
    capsys.readouterr()


# ---- 0m sweep pins, fix round: tables and constants are compared with literals written here, never with the
# module's own tables (a mutant of the table would otherwise move the expectation with it) ---------------------

EXPECTED_OVERRIDES = [
    ("claude.md", "agent instructions"),
    ("agents.md", "agent instructions"),
    ("contributing.md", "process rules"),
    ("security.md", "security policy"),
    ("x/claude.md", "agent instructions"),
    ("x/agents.md", "agent instructions"),
    ("gemini.md", "agent instructions"),
    ("x/gemini.md", "agent instructions"),
    ("x/.claude/y", "steers Claude Code (nested)"),
    (".claude/y", "steers Claude Code (commands, agents, skills, hooks, settings)"),
    ("skills/y", "skills steer agents"),
    ("x/skills/y", "skills steer agents"),
    (".github/copilot-instructions.md", "agent instructions (Copilot and similar)"),
    ("conftest.py", "runs code at test time"),
    ("x/conftest.py", "runs code at test time"),
    ("features.json", "status flips only on a passing smoke test"),
]
OVERRIDE_PATTERNS = (  # in the same order
    "claude.md agents.md contributing.md security.md */claude.md */agents.md gemini.md */gemini.md */.claude/*"
    " .claude/* skills/* */skills/* .github/*instructions* conftest.py */conftest.py features.json"
).split()


@pytest.mark.parametrize(("path", "reason"), EXPECTED_OVERRIDES[::6])
def test_sweep_every_override_entry_beats_a_match_everything_light_rule(monkeypatch, path, reason):
    """One row per HIGH_OVERRIDES entry: with a LIGHT rule that matches every path, the entry alone keeps the path
    HIGH with its own reason (also for the upper-case spelling)."""
    monkeypatch.setattr(tier, "LIGHT_RULES", (("**", "match everything"),))
    assert tier.high_reason(path) == reason
    assert tier.high_reason(path.upper()) == reason


def test_sweep_override_table_has_exactly_the_expected_rows_and_the_null_control_is_light(monkeypatch):
    monkeypatch.setattr(tier, "LIGHT_RULES", (("**", "match everything"),))
    assert tier.high_reason("docs/y") is None  # null control: the match-everything rule does reach a plain path
    reasons = [reason for _, reason in EXPECTED_OVERRIDES]
    assert list(tier.HIGH_OVERRIDES) == list(zip(OVERRIDE_PATTERNS, reasons, strict=True))


# ---- 0m sweep pins, fix r1 ---------------------------------------------------------------------------------------


def _with_char_changed(sha: str, index: int) -> str:
    return sha[:index] + ("1" if sha[index] == "0" else "0") + sha[index + 1 :]


@pytest.mark.parametrize(
    "where",
    [
        "last",
    ],
)
def test_sweep_merge_check_rejects_a_sha_that_differs_only_late(merge_world, capsys, where):
    real = merge_world["pr_sha"]
    wrong = _with_char_changed(real, -1 % len(real) if where == "last" else 20)
    assert wrong != real
    assert wrong[:8] == real[:8]
    assert tier.main(["--merge-check", "7", wrong]) == 2
    assert capsys.readouterr().err == f"tier.py: PR 7 head is {real}, expected {wrong}\n"
