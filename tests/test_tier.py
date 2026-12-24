"""Tests for scripts/tier.py (pure classify() plus the git path on a tiny temp repo).

When you add LIGHT_RULES / HIGH_OVERRIDES entries in scripts/tier.py, add one test per entry here.
"""

import contextlib
import importlib.util
import os
import re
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


# T4: the LIGHT list is exactly the two template names (owner 2026-12-07; parse.py and cli_text.py HIGH after PR gates).
LIGHT_NAMES = ["CHANGELOG.md", "LICENSE"]


def test_light_list_is_exactly_the_two_names():
    assert [glob for glob, _ in tier.LIGHT_RULES] == LIGHT_NAMES


def test_null_control_third_light_rule_turns_the_pin_red(monkeypatch):
    monkeypatch.setattr(tier, "LIGHT_RULES", (*tier.LIGHT_RULES, ("src/moss/cli_text.py", "x")))
    assert [glob for glob, _ in tier.LIGHT_RULES] != LIGHT_NAMES


# T2: parse.py, cli_text.py and their lookalikes are HIGH.
@pytest.mark.parametrize(
    "path",
    [
        "src/moss/parse.py",
        "src/moss/cli_text.py",
        "src/moss/parse.py.orig",
        "src/moss/sub/parse.py",
        "tests/test_parse.py",
        "src/moss/cli_text.py.orig",
        "src/moss/sub/cli_text.py",
        "src/moss/Cli_text.py",
        "src/moss/cli_text_py",
        "tests/test_cli_text.py",
        "src/moss/cli_text.pyc",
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


def test_null_control_changelog_without_the_test_file_is_light():
    assert tier.classify(["CHANGELOG.md"]) == ("LIGHT", [])


def test_unknown_new_file_is_high():
    level, why = tier.classify(["brand_new_thing.txt"])
    assert level == "HIGH"
    assert [p for p, _ in why] == ["brand_new_thing.txt"]


def test_src_module_is_high_by_default():
    assert tier.classify(["src/moss/core.py"])[0] == "HIGH"


def test_mixed_lists_only_the_high_file():
    level, why = tier.classify(["CHANGELOG.md", "src/moss/core.py", "LICENSE"])
    assert level == "HIGH"
    assert [p for p, _ in why] == ["src/moss/core.py"]
    assert all(reason for _, reason in why)


# T15: an empty change set (wrong BASE or HEAD) is HIGH, never LIGHT.
def test_empty_change_set_is_high():
    level, why = tier.classify([])
    assert level == "HIGH"
    assert len(why) == 1
    assert why[0][1] == "no changed files (wrong BASE or HEAD?)"


def test_null_control_template_classify_gives_light_for_empty():
    """The template rule (`high` empty means LIGHT) would call an empty change set LIGHT: that is the red cell."""

    def template_classify(paths):
        high = [(p, why) for p in paths if (why := tier.high_reason(p)) is not None]
        return ("HIGH" if high else "LIGHT"), high

    assert template_classify([]) == ("LIGHT", [])


def test_main_empty_diff_is_high(tmp_path, monkeypatch, capsys, _git_env):
    monkeypatch.chdir(make_repo(tmp_path))
    assert tier.main(["main"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "HIGH"
    assert any("no changed files" in line for line in lines[1:])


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


def test_delete_only_high_file(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    (repo / "x.py").write_text("print(1)")
    git(repo, "checkout", "-q", "main")
    commit_all(repo, "add x")
    git(repo, "checkout", "-q", "-b", "del")
    git(repo, "rm", "-q", "x.py")
    commit_all(repo, "delete")
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "HIGH"
    assert lines[1].startswith("file: x.py  (")


def test_non_ascii_name_is_not_quoted(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    (repo / "tests").mkdir()
    (repo / "tests" / ("test_" + chr(0xE4) + ".py")).write_text("a")
    commit_all(repo)
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "HIGH"
    assert lines[1] == "file: tests/test_" + chr(0xE4) + ".py  (not on the LIGHT list)"


@pytest.mark.parametrize(
    "path",
    [
        "CLAUDE.md",
        "AGENTS.md",
        "CONTRIBUTING.md",
        "sub/CLAUDE.md",
        "sub/dir/AGENTS.md",
        "tests/conftest.py",
        "features.json",
    ],
)
def test_agent_docs_are_high(path):
    level, why = tier.classify([path])
    assert level == "HIGH"
    assert [p for p, _ in why] == [path]


@pytest.mark.parametrize("path", ["claude.MD", "Tests/conftest.PY", "Features.JSON"])
def test_overrides_ignore_case(path):
    assert tier.classify([path])[0] == "HIGH"


def test_docs_are_high_unless_the_project_adds_them():
    assert tier.classify(["docs/notes.md"])[0] == "HIGH"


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


def test_non_utf8_name_does_not_raise(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    (repo / "blob.txt").write_text("a")
    sha = git(repo, "hash-object", "-w", "blob.txt").stdout.decode().strip()
    name = b"src/\xff.py"
    git(repo, "update-index", "--add", "--cacheinfo", b"100644," + sha.encode() + b"," + name)
    git(repo, "commit", "-q", "-m", "odd")
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "HIGH"
    assert out[1].endswith("  (not on the LIGHT list)")


def test_main_bad_base_exits_2(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    monkeypatch.chdir(repo)
    assert tier.main(["no-such-ref"]) == 2
    cap = capsys.readouterr()
    assert cap.out == ""
    assert cap.err.strip()


@pytest.mark.parametrize(
    "path",
    [
        ".claude/commands/x.md",
        ".claude/agents/a.md",
        ".claude/skills/s/SKILL.md",
        ".claude/settings.json",
        "skills/s/SKILL.md",
        "sub/skills/s/SKILL.md",
        ".github/copilot-instructions.md",
        ".github/instructions/py.instructions.md",
        "GEMINI.md",
        "sub/GEMINI.md",
    ],
)
def test_agent_steering_files_are_high_even_as_markdown(path):
    level, why = tier.classify([path])
    assert level == "HIGH"
    assert [p for p, _ in why] == [path]
    assert why[0][1] != tier.HIGH_DEFAULT  # caught by an override, not by the default


def test_docs_lookalikes_are_high():
    assert tier.classify(["docs/skills-overview.md", "docs/claude-notes.md"])[0] == "HIGH"


MUST_BE_HIGH = [
    "src/moss/prompt.md",
    "prompts/system.md",
    "commands/x.md",
    "agents/x.md",
    "CLAUDE.local.md",
    "AGENT.md",
    "notes.md",
    "docs/../AGENTS.md",
    "docs/sub/deep.md",
    "docs/prompt.md",
    "docs/SKILL.md",
    "docs/guide.md",
    "docs/agent.md",
    "docs/copilot-instructions.md",
    "tests/fixtures/prompt.md",
    "tests/data/x.txt",
    "tests/conftest.py",
    "tests/helper.py",
    "tests/test_dir/data.py",
    "tests/__init__.py",
    "tests/.claude/commands/x.md",
    "/abs/README.md",
    "tests/test_x.py/evil.md",  # a pattern must consume the whole path
    "tests/test_x.py/y",
    "tests/skills/test_x.py",  # HIGH_OVERRIDES win over LIGHT
    "tests/.claude/test_x.py",
    "tests/test_smoke.py",
    "tests/test_features.py",
    "tests",
    "README.md",  # agents read it
    ".github/PULL_REQUEST_TEMPLATE.md",  # holds the Tier field
    "tests/test_x.py",  # a test module can end pytest with rc 0 and zero tests
    "tests/sub/test_y.py",
    "tests/a/b/test_z.py",
    "tests/test_tier.py",
    "tests/sub/../test_y.py",  # `..` guard: would match tests/**/test_*.py
]


@pytest.mark.parametrize("path", MUST_BE_HIGH)
def test_unlisted_markdown_and_odd_paths_are_high(path):
    level, why = tier.classify([path])
    assert level == "HIGH"
    assert [p for p, _ in why] == [path]


def test_null_control_round4_light_list_turns_rows_red(monkeypatch):
    """With the old README / PR template / test-module LIGHT rules, these rows would be LIGHT."""
    old = (
        ("CHANGELOG.md", "x"),
        ("LICENSE", "x"),
        ("README.md", "old"),
        (".github/PULL_REQUEST_TEMPLATE.md", "old"),
        ("tests/test_*.py", "old"),
        ("tests/**/test_*.py", "old"),
    )
    monkeypatch.setattr(tier, "LIGHT_RULES", old)
    red = {p for p in MUST_BE_HIGH if tier.classify([p])[0] == "LIGHT"}
    assert {
        "README.md",
        ".github/PULL_REQUEST_TEMPLATE.md",
        "tests/test_x.py",
        "tests/sub/test_y.py",
        "tests/a/b/test_z.py",
        "tests/test_smoke.py",
        "tests/test_features.py",
        "tests/test_tier.py",
    } <= red


def test_null_control_old_docs_and_tests_rules_turn_rows_red(monkeypatch):
    """With the oldest `docs/*.md` + `tests/*` LIGHT rules (fnmatch, `*` crosses `/`), these rows would be LIGHT."""
    old = (("docs/*.md", "old"), ("tests/*", "old"))
    monkeypatch.setattr(tier, "LIGHT_RULES", old)
    monkeypatch.setattr(tier, "_light_match", lambda pattern, path: tier.fnmatchcase(path, pattern))
    red = {p for p in MUST_BE_HIGH if tier.classify([p])[0] == "LIGHT"}
    assert {"docs/prompt.md", "docs/SKILL.md", "tests/fixtures/prompt.md", "tests/data/x.txt", "tests/helper.py"} <= red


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


def test_project_light_rule_does_not_beat_overrides(monkeypatch):
    monkeypatch.setattr(tier, "LIGHT_RULES", (*tier.LIGHT_RULES, ("docs/**", "project: docs not loaded by anything")))
    assert tier.classify(["docs/x/y.txt"]) == ("LIGHT", [])
    level, why = tier.classify(["docs/x/CLAUDE.md"])
    assert level == "HIGH"
    assert why[0][1] == "agent instructions"


def test_bare_directory_name_is_high_without_exception():
    assert tier.classify(["tests"])[0] == "HIGH"


def test_overrides_beat_a_project_light_rule_for_tests(monkeypatch):
    monkeypatch.setattr(tier, "LIGHT_RULES", (*tier.LIGHT_RULES, ("tests/**", "project rule")))
    assert tier.classify(["tests/a/b.py"]) == ("LIGHT", [])
    for path in ("tests/skills/test_x.py", "tests/.claude/test_x.py", "tests/conftest.py", "tests/sub/conftest.py"):
        assert tier.classify([path])[0] == "HIGH", path


BODY = "intro\r\n\r\nTier: LIGHT\r\n\r\nmore"


@pytest.mark.parametrize(
    ("text", "want"),
    [
        (BODY, "LIGHT"),
        ("Tier: HIGH\n", "HIGH"),
        ("Tier: HIGH\nTier: LIGHT\n", "LIGHT"),
        ("", None),
        ("tier: light", None),
        ("<!-- Tier: LIGHT -->", None),
        ("Tier: LIGHTER", None),
        (" Tier: LIGHT", None),
    ],
)
def test_declared_tier_exact_line(text, want):
    assert tier.declared_tier(text) == want


@pytest.mark.parametrize(
    ("level", "declared", "want"),
    [
        ("HIGH", "LIGHT", True),
        ("HIGH", "HIGH", False),
        ("HIGH", None, False),
        ("LIGHT", "LIGHT", False),
        ("LIGHT", None, False),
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


def test_null_control_do_nothing_high_reason_turns_the_high_rows_red(monkeypatch):
    """T1 null control: a `high_reason` that always returns None makes every MUST_BE_HIGH path LIGHT."""
    assert all(tier.classify([p])[0] == "HIGH" for p in MUST_BE_HIGH)
    monkeypatch.setattr(tier, "high_reason", lambda path, special=False: None)
    assert all(tier.classify([p])[0] == "LIGHT" for p in MUST_BE_HIGH)


# T7: no template placeholder is left in the two files (null control: a template-style text matches).
PLACEHOLDER = re.compile(r"\{PROJECT\}|\{package\}")


@pytest.mark.parametrize("rel", ["scripts/tier.py", "tests/test_tier.py"])
def test_no_template_placeholder_is_left(rel):
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert len(PLACEHOLDER.findall(text)) == 0


def test_null_control_placeholder_pattern_matches_a_template_text():
    # built from parts so that this file does not match itself
    assert len(PLACEHOLDER.findall("src/" + "{pack" + "age}/x.py and " + "{PROJ" + "ECT}")) == 2


# T11: CONTRIBUTING carries the merge-check procedure (text witness only).
CONTRIBUTING = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "needle", ["core.hooksPath=/dev/null", "--merge-check", "python3 -I -", "PR code still runs in CI before review"]
)
def test_contributing_names_the_merge_check_parts(needle):
    assert CONTRIBUTING.count(needle) >= 1


def test_contributing_never_uses_fetch_head():
    assert "FETCH_HEAD" not in CONTRIBUTING


def test_null_control_a_text_without_the_merge_check_has_no_hits():
    assert "--merge-check" not in "Every PR is HIGH. There is no path filter."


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


def test_null_control_template_printable_and_format_are_red():
    def template_printable(path):
        return path.encode("utf-8", "backslashreplace").decode("utf-8")

    assert "\n" in template_printable("a\nb.py")
    assert "\x1b" in template_printable("a\x1bb.py")
    assert "\u202e" in template_printable("a\u202eb.py")
    assert f"{template_printable('::error::x')}  (r)".startswith("::")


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


# T18: the PR template declares HIGH; the LIGHT population of the real tree is the two names.
PR_TEMPLATE = ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md"


def test_pr_template_declares_high():
    assert tier.declared_tier(PR_TEMPLATE.read_text(encoding="utf-8")) == "HIGH"


def test_null_control_pr_template_with_light_line_declares_light():
    text = PR_TEMPLATE.read_text(encoding="utf-8").replace("Tier: HIGH", "Tier: LIGHT")
    assert tier.declared_tier(text) == "LIGHT"


def _tree_paths():
    paths = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in {".git", ".venv", "__pycache__"}]
        rel_dir = Path(dirpath).relative_to(ROOT)
        paths += [(rel_dir / f).as_posix() for f in filenames]
    return paths


def _light_population():
    return {p for p in _tree_paths() if tier.high_reason(p) is None}


def test_light_population_of_the_tree_is_the_two_names_at_most():
    light = _light_population()
    assert light <= set(LIGHT_NAMES)


def test_null_control_a_widened_rule_turns_the_population_red(monkeypatch):
    monkeypatch.setattr(tier, "LIGHT_RULES", (*tier.LIGHT_RULES, ("src/moss/*.py", "widened")))
    assert not _light_population() <= set(LIGHT_NAMES)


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
        ("7", "abc1234"),
        ("7", "A" * 40),
        ("7", SHA_A + "\n"),
        ("7", SHA_A + " "),
        ("-1", SHA_A),
        ("7x", SHA_A),
        ("7\n", SHA_A),
        ("0", SHA_A),
        ("07", SHA_A),
        ("12345678", SHA_A),
        ("\u0667", SHA_A),
        ("", SHA_A),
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


@pytest.mark.parametrize("extra", [["7"], ["7", SHA_A, "extra"], []])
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


# F5: the `--auto` ban covers every PR (moss is stricter than the template).
def test_contributing_bans_auto_merge_for_every_pr():
    assert "Never use `gh pr merge --auto` on any PR" in CONTRIBUTING


def test_null_control_template_wording_limits_the_ban_to_high_prs():
    assert "Never use `gh pr merge --auto` on any PR" not in "Never use `gh pr merge --auto` on a HIGH PR;"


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


# D: the fetch checks objects, the diff does not ignore submodules; both pinned on the real argv.
def test_merge_check_argv_pins(merge_world, monkeypatch, capsys):
    seen = []
    real = tier._git

    def spy(*args):
        seen.append(args)
        return real(*args)

    monkeypatch.setattr(tier, "_git", spy)
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"]]) == 0
    fetch = next(a for a in seen if "fetch" in a)
    assert "transfer.fsckObjects=true" in fetch
    assert fetch[fetch.index("transfer.fsckObjects=true") - 1] == "-c"
    assert "core.hooksPath=/dev/null" in fetch
    diff = next(a for a in seen if "diff" in a)
    assert "--ignore-submodules=none" in diff
    capsys.readouterr()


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

USAGE_TEXT = "usage: tier.py BASE [--declared LIGHT|HIGH | --declared-from-env NAME] | --merge-check N SHA\n"


def test_sweep_odd_path_reason_text_and_segment_rule():
    """Reason text of an odd path; `..` is a path segment, not a substring."""
    odd = "absolute path or '..' segment"
    assert tier.classify(["/etc/x"]) == ("HIGH", [("/etc/x", odd)])
    assert tier.classify(["a/../b"]) == ("HIGH", [("a/../b", odd)])
    assert tier.classify(["v1..2/x"]) == ("HIGH", [("v1..2/x", "not on the LIGHT list")])


@pytest.mark.parametrize("base", ["-x", "--output=y"])
def test_sweep_option_like_base_is_refused_before_any_git_call(monkeypatch, capsys, base):
    def boom(*args):
        raise AssertionError("git must not be called")

    monkeypatch.setattr(tier, "_git", boom)
    assert tier.main([base]) == 2
    cap = capsys.readouterr()
    assert cap.out == ""
    assert cap.err == f"tier.py: BASE must not start with '-': {base!r}\n"


def test_sweep_usage_text_is_printed_on_stderr(monkeypatch, capsys):
    def boom(*args):
        raise AssertionError("git must not be called")

    monkeypatch.setattr(tier, "_git", boom)
    for argv in ([], ["--merge-check"], ["--merge-check", "7"], ["main", "--declared"], ["a", "b"]):
        assert tier.main(argv) == 2
        cap = capsys.readouterr()
        assert (cap.out, cap.err) == ("", USAGE_TEXT)


def test_sweep_declared_from_env_option_is_not_mistaken_for_declared(tmp_path, monkeypatch, capsys, _git_env):
    """`BASE --declared-from-env LIGHT` reads the variable named LIGHT; it is not the claim `--declared LIGHT`."""
    repo = make_repo(tmp_path)
    (repo / "x.py").write_text("print(1)")
    commit_all(repo)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("LIGHT", raising=False)
    assert tier.main(["main", "--declared-from-env", "LIGHT"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "HIGH"


def test_sweep_declared_line_allows_only_space_tab_cr_before_the_end():
    for tail in ("\x0c", "\x0b", "\u00a0", "\u2003"):
        assert tier.declared_tier("Tier: LIGHT" + tail) is None
    assert tier.declared_tier("Tier: LIGHT \t\r\nrest") == "LIGHT"


def test_sweep_printable_escapes_paragraph_separator_and_keeps_zs_raw():
    assert tier._printable("a\u2029b") == "a\\u2029b"
    assert tier._printable("a\u2028b") == "a\\u2028b"
    assert tier._printable("a\u00a0b") == "a\u00a0b"  # Zs: known-open, printed raw (see the _printable docstring)
    assert tier._printable("a\u3000b") == "a\u3000b"


def test_sweep_git_failure_text_is_stripped_and_a_missing_git_is_caught(monkeypatch, capsys):
    def boom(*args):
        raise subprocess.CalledProcessError(128, ["git"], stderr="fatal: x\n")

    monkeypatch.setattr(tier, "_git", boom)
    assert tier.main(["main"]) == 2
    assert capsys.readouterr().err == "tier.py: git failed: fatal: x\n"

    def missing(*args):
        raise FileNotFoundError("git")

    monkeypatch.setattr(tier, "_git", missing)
    assert tier.main(["main"]) == 2
    assert capsys.readouterr().err == "tier.py: git failed: git\n"


def test_sweep_changed_git_argv(monkeypatch):
    seen = []

    def fake(*args):
        seen.append(args)
        return "abc123\n" if args[0] == "rev-parse" else ""

    monkeypatch.setattr(tier, "_git", fake)
    assert tier.changed("main") == ([], frozenset())
    assert seen == [
        ("rev-parse", "--verify", "--end-of-options", "main^{commit}"),
        ("diff", "--raw", "-z", "--no-renames", "--ignore-submodules=none", "abc123...HEAD"),
    ]


def test_sweep_rename_lists_the_new_path_too(tmp_path, monkeypatch, capsys, _git_env):
    """With rename detection on, the raw output has three tokens per entry and the new path would be lost."""
    repo = make_repo(tmp_path)
    git(repo, "checkout", "-q", "main")
    (repo / "CHANGELOG.md").write_text("entry\n" * 20)
    commit_all(repo, "add changelog")
    git(repo, "checkout", "-q", "-b", "ren")
    git(repo, "mv", "CHANGELOG.md", "notes.md")
    commit_all(repo, "rename")
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0
    assert capsys.readouterr().out.splitlines() == ["HIGH", "file: notes.md  (not on the LIGHT list)"]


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


def test_sweep_a_mode_change_to_executable_alone_is_not_special(tmp_path, monkeypatch, capsys, _git_env):
    repo = make_repo(tmp_path)
    git(repo, "checkout", "-q", "main")
    (repo / "CHANGELOG.md").write_text("entry\n")
    commit_all(repo, "add changelog")
    git(repo, "checkout", "-q", "-b", "mode")
    git(repo, "update-index", "--chmod=+x", "CHANGELOG.md")
    git(repo, "commit", "-q", "-m", "chmod")
    monkeypatch.chdir(repo)
    assert tier.main(["main"]) == 0
    assert capsys.readouterr().out.splitlines() == ["LIGHT"]


@pytest.mark.parametrize(
    ("n", "sha"),
    [("7", SHA_A + "a"), ("7", "g" * 40), ("7", "a" * 39), ("7", "0" * 40 + "\n"), ("99999999", SHA_A)],
)
def test_sweep_merge_check_malformed_input_never_reaches_git(tmp_path, monkeypatch, capsys, n, sha):
    def boom(*args):
        raise AssertionError("git must not be called")

    monkeypatch.setattr(tier, "_git", boom)
    monkeypatch.chdir(tmp_path)
    assert tier.main(["--merge-check", n, sha]) == 2
    assert capsys.readouterr().out == ""


def test_sweep_merge_check_extra_argument_is_a_usage_error(merge_world, capsys):
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"], "extra"]) == 2
    cap = capsys.readouterr()
    assert (cap.out, cap.err) == ("", USAGE_TEXT)


def test_sweep_merge_check_wrong_sha_message(merge_world, capsys):
    assert tier.main(["--merge-check", "7", merge_world["main_tip"]]) == 2
    err = capsys.readouterr().err
    assert err == f"tier.py: PR 7 head is {merge_world['pr_sha']}, expected {merge_world['main_tip']}\n"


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


def test_sweep_merge_check_fetches_main_by_its_own_refspec_and_fetches_no_tags(merge_world, capsys):
    """Only the explicit refspecs may move the refs: the clone's own fetch config is removed first."""
    local, remote = merge_world["local"], merge_world["remote"]
    git(local, "config", "--unset-all", "remote.origin.fetch")
    git(remote, "tag", "v1", merge_world["main_tip"])
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"]]) == 0
    assert capsys.readouterr().out.splitlines() == ["HIGH", "file: x.py  (not on the LIGHT list)"]
    assert _git_out(local, "rev-parse", "refs/remotes/origin/main") == merge_world["main_tip"]
    assert _git_out(local, "tag", "-l") == ""


def test_sweep_merge_check_accepts_rewound_main_and_pr_heads(merge_world, capsys):
    """Both refspecs force-update (`+`): a rewound main or a rewound PR head must not make the fetch fail."""
    local, remote = merge_world["local"], merge_world["remote"]
    git(local, "config", "--unset-all", "remote.origin.fetch")
    assert tier.main(["--merge-check", "7", merge_world["pr_sha"]]) == 0
    capsys.readouterr()
    base_sha = _git_out(remote, "rev-parse", "main~1")
    git(remote, "update-ref", "refs/heads/main", base_sha)  # main rewound (not a fast-forward)
    git(remote, "update-ref", "refs/pull/7/head", merge_world["main_tip"])  # PR head rewound
    assert tier.main(["--merge-check", "7", merge_world["main_tip"]]) == 0
    assert capsys.readouterr().out.splitlines() == ["HIGH", "file: newmain.txt  (not on the LIGHT list)"]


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


@pytest.mark.parametrize(("path", "reason"), EXPECTED_OVERRIDES, ids=[p for p, _ in EXPECTED_OVERRIDES])
def test_sweep_every_override_entry_beats_a_match_everything_light_rule(monkeypatch, path, reason):
    """One row per HIGH_OVERRIDES entry: with a LIGHT rule that matches every path, the entry alone keeps the path
    HIGH with its own reason (also for the upper-case spelling)."""
    monkeypatch.setattr(tier, "LIGHT_RULES", (("**", "match everything"),))
    assert tier.high_reason(path) == reason
    assert tier.high_reason(path.upper()) == reason


def test_sweep_override_table_has_exactly_the_expected_rows_and_the_null_control_is_light(monkeypatch):
    monkeypatch.setattr(tier, "LIGHT_RULES", (("**", "match everything"),))
    assert tier.high_reason("docs/y") is None  # null control: the match-everything rule does reach a plain path
    assert len(tier.HIGH_OVERRIDES) == len(EXPECTED_OVERRIDES)


def test_sweep_tables_and_reason_constants_are_pinned_by_value():
    assert tier.LIGHT_RULES == (("CHANGELOG.md", "changelog"), ("LICENSE", "license"))
    assert tier.HIGH_DEFAULT == "not on the LIGHT list"
    assert tier.HIGH_SPECIAL == "symlink or submodule"
    assert tier.HIGH_ODD_PATH == "absolute path or '..' segment"
    assert tier.HIGH_NO_CHANGES == "no changed files (wrong BASE or HEAD?)"
    assert tier.SPECIAL_MODES == frozenset({"120000", "160000"})
    assert tier.UNPRINTABLE == frozenset({"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"})
    assert tier.MAIN_REF == "refs/remotes/origin/main"


def test_sweep_double_star_needs_at_least_one_directory():
    m = tier._light_match
    assert not m("docs/**", "docs")
    assert m("docs/**", "docs/a")
    assert m("docs/**", "docs/a/b")


def test_sweep_merge_check_malformed_input_message(tmp_path, monkeypatch, capsys):
    def boom(*args):
        raise AssertionError("git must not be called")

    monkeypatch.setattr(tier, "_git", boom)
    assert tier.main(["--merge-check", "7", "abc"]) == 2
    cap = capsys.readouterr()
    assert cap.out == ""
    assert cap.err == ("tier.py: usage: tier.py --merge-check N SHA (N = PR number, SHA = 40 lowercase hex)\n")


def test_sweep_main_diffs_against_head_and_git_runs_with_pinned_subprocess_options(monkeypatch):
    seen = []

    def fake_changed(base, head="HEAD"):
        seen.append((base, head))
        return [], frozenset()

    monkeypatch.setattr(tier, "changed", fake_changed)
    assert tier.main(["main"]) == 0
    assert seen == [("main", "HEAD")]
    monkeypatch.undo()
    calls = []

    class Done:
        stdout = ""

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return Done()

    monkeypatch.setattr(tier.subprocess, "run", fake_run)
    tier._git("status")
    cmd, kwargs = calls[0]
    assert cmd == ["git", "-c", "core.fsmonitor=false", "status"]
    assert kwargs["check"] is True
    assert kwargs["capture_output"] is True
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["errors"] == "surrogateescape"
    assert kwargs["timeout"] == 60


def test_sweep_declared_light_on_high_change_message(monkeypatch, capsys):
    monkeypatch.setattr(tier, "changed", lambda base, head="HEAD": (["x.py"], frozenset()))
    assert tier.main(["main", "--declared", "LIGHT"]) == 3
    cap = capsys.readouterr()
    assert cap.err == "tier.py: declared Tier: LIGHT but the changed files are HIGH\n"
    assert cap.out.splitlines() == ["HIGH", "file: x.py  (not on the LIGHT list)"]


# ---- 0m sweep pins, fix r1 ---------------------------------------------------------------------------------------


def _with_char_changed(sha: str, index: int) -> str:
    return sha[:index] + ("1" if sha[index] == "0" else "0") + sha[index + 1 :]


@pytest.mark.parametrize("where", ["last", "middle"])
def test_sweep_merge_check_rejects_a_sha_that_differs_only_late(merge_world, capsys, where):
    real = merge_world["pr_sha"]
    wrong = _with_char_changed(real, -1 % len(real) if where == "last" else 20)
    assert wrong != real
    assert wrong[:8] == real[:8]
    assert tier.main(["--merge-check", "7", wrong]) == 2
    assert capsys.readouterr().err == f"tier.py: PR 7 head is {real}, expected {wrong}\n"


@pytest.mark.parametrize("path", ["CHANGELOG.md/evil.py", "LICENSE/x"])
def test_sweep_paths_under_a_light_file_name_are_high(path):
    level, why = tier.classify([path])
    assert level == "HIGH"
    assert [p for p, _ in why] == [path]


# Part 0h, row C2: the container files are HIGH (default rule; they are not on the LIGHT list).
CONTAINER_PATHS = [
    "Dockerfile",
    "compose.yaml",
    ".dockerignore",
    "scripts/container_check.sh",
    "scripts/container_policy.py",
    "scripts/container_anything_new.sh",
    "tests/live/run.sh",
    "tests/live/test_container_live.py",
    "tests/live/README.md",
]


@pytest.mark.parametrize("path", CONTAINER_PATHS, ids=[p.replace("/", "~") for p in CONTAINER_PATHS])
def test_c2_container_files_are_high(path):
    assert tier.classify([path])[0] == "HIGH"
    assert tier.classify(["CHANGELOG.md", path])[0] == "HIGH"
    assert tier.high_reason(path) is not None


def test_c2_null_control_a_light_path_is_still_light():
    assert tier.classify(["CHANGELOG.md"]) == ("LIGHT", [])
    assert tier.high_reason("CHANGELOG.md") is None
