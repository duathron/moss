"""Rows L8-L14, L16, L19: ci / staged / msg / hash / new-key against throw-away git repos."""

import hashlib
import io
import os
import re
import shutil
import subprocess
import types
from collections.abc import Callable
from pathlib import Path

import pytest
from leak_world import HASHES, KEY, PHONE, SECRET_ENV, TERM, Repo, extra_hashes, fake_git, short, tweak_raw_log

from moss import leakcheck

LEAK_LINE = "Erika Musterfrau\n"


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Made once and copied for each test: an empty repository and one with three commits."""
    root = tmp_path_factory.mktemp("made")
    for name in ("empty", "three"):
        (root / name).mkdir()
        repo = Repo(root / name)
    repo.commit({"a.txt": "one\n"}, "first")
    repo.commit({"b.txt": "two\n"}, "second")
    repo.commit({"a.txt": "one\nthree\n"}, "third")
    return root


@pytest.fixture
def repo(tmp_path: Path, made: Path) -> Repo:
    return Repo(tmp_path, like=made / "empty")


@pytest.fixture
def three(tmp_path: Path, made: Path) -> Repo:
    return Repo(tmp_path, like=made / "three")


def ci(repo: Repo, **kw: object):  # noqa: ANN201
    return repo.run("ci", **kw)  # type: ignore[arg-type]


# ---- L8


def test_ci_clean(three: Repo) -> None:
    three.git("tag", "-a", "v1", "-m", "release one")
    r = ci(three)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_ci_clean_with_merge(repo: Repo) -> None:
    repo.commit({"a.txt": "one\n"})
    repo.git("checkout", "-q", "-b", "side")
    repo.commit({"s.txt": "side\n"})
    repo.git("checkout", "-q", "main")
    repo.commit({"m.txt": "main\n"})
    repo.git("merge", "-q", "--no-ff", "side", "-m", "merge side")
    r = ci(repo)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_ci_hit_on_a_side_branch_of_a_merge(repo: Repo) -> None:
    repo.commit({"a.txt": "one\n"})
    repo.git("checkout", "-q", "-b", "side")
    repo.commit({"s.txt": LEAK_LINE})
    repo.git("checkout", "-q", "main")
    repo.commit({"m.txt": "main\n"})
    repo.git("merge", "-q", "--no-ff", "side", "-m", "merge side")
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: s.txt:1\n")


# ---- L9


def test_ci_term_in_blob_at_head(repo: Repo) -> None:
    repo.commit({"a.txt": "one\n"})
    repo.commit({"notes.txt": f"x\ny\n{LEAK_LINE}z\n"})
    repo.commit({"c.txt": "c\n"})
    r = ci(repo)
    assert (r.returncode, r.stdout, r.stderr) == (1, "", "leak: notes.txt:3\n")


def test_ci_term_only_in_deleted_blob(repo: Repo) -> None:
    repo.commit({"a.txt": "one\n"})
    repo.commit({"old.txt": f"x\n{LEAK_LINE}"})
    repo.git("rm", "-q", "old.txt")
    repo.git("commit", "-q", "-m", "drop")
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: old.txt:2\n")


def test_ci_every_hit_line_is_reported_once(repo: Repo) -> None:
    repo.commit({"n.txt": f"{LEAK_LINE}x\n{LEAK_LINE}Tel 0151 0000000 {LEAK_LINE}y\n"})
    r = ci(repo)
    assert r.stderr == "leak: n.txt:1\nleak: n.txt:3\nleak: n.txt:4\n"


def test_ci_term_in_commit_message(repo: Repo) -> None:
    repo.commit({"a.txt": "1\n"}, "first")
    second = repo.commit({"b.txt": "2\n"}, "about Erika Musterfrau")
    repo.commit({"c.txt": "3\n"}, "third")
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, f"leak: commit {short(second)} message\n")


def test_ci_term_in_message_body_and_trailer(repo: Repo) -> None:
    sha = repo.commit({"a.txt": "1\n"}, "subject\n\nbody line\nCo-Authored-By: Erika Musterfrau <e@example.invalid>")
    r = ci(repo)
    assert r.stderr == f"leak: commit {short(sha)} message\n"


@pytest.mark.parametrize(
    ("env", "role"),
    [
        ({"GIT_AUTHOR_NAME": "Erika Musterfrau"}, "author"),
        ({"GIT_AUTHOR_EMAIL": "erika.musterfrau@example.invalid"}, "author"),
        ({"GIT_COMMITTER_NAME": "Erika Musterfrau"}, "committer"),
        ({"GIT_COMMITTER_EMAIL": "erika.musterfrau@example.invalid"}, "committer"),
    ],
)
def test_ci_term_in_identity(repo: Repo, env: dict[str, str], role: str) -> None:
    repo.commit({"a.txt": "1\n"}, "first")
    sha = repo.commit({"b.txt": "2\n"}, "second", env=env)
    repo.commit({"c.txt": "3\n"}, "third")
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, f"leak: commit {short(sha)} {role}\n")


def test_ci_term_in_tag_message(three: Repo) -> None:
    three.git("tag", "-a", "v1", "-m", "release one")
    three.git("tag", "-a", "v2", "-m", "release for Erika Musterfrau")
    three.git("tag", "light")
    r = ci(three)
    assert (r.returncode, r.stderr) == (1, f"leak: tag {short(three.rev('v2'))}\n")


def test_ci_term_in_path(repo: Repo) -> None:
    repo.commit({"a.txt": "1\n"})
    sha = repo.commit({"docs/erika-musterfrau.txt": "clean\n"})
    r = ci(repo)
    blob = repo.rev("HEAD:docs/erika-musterfrau.txt")
    assert sha != blob
    assert (r.returncode, r.stdout, r.stderr) == (1, "", f"leak: path of {short(blob)}\n")


def test_ci_term_in_pr_title(three: Repo) -> None:
    r = ci(three, env={"MOSS_PR_TITLE": "Add Erika Musterfrau"})
    assert (r.returncode, r.stderr) == (1, "leak: pr title\n")
    r = ci(three, env={"MOSS_PR_TITLE": "Add a thing"})
    assert (r.returncode, r.stderr) == (0, "")
    r = ci(three, env={"MOSS_PR_TITLE": ""})
    assert (r.returncode, r.stderr) == (0, "")


def test_ci_space_and_umlaut_paths(repo: Repo) -> None:
    repo.commit({"a b.txt": LEAK_LINE, "\u00fc.txt": "x\n" + LEAK_LINE, "clean.txt": "x\n"})
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: a b.txt:1\nleak: \u00fc.txt:2\n")


def test_ci_one_blob_under_two_names_is_reported_once(repo: Repo) -> None:
    repo.commit({"b.txt": LEAK_LINE, "a.txt": LEAK_LINE})
    r = ci(repo)
    assert r.stderr == "leak: a.txt:1\n"


def test_ci_path_with_newline_is_escaped(repo: Repo) -> None:
    repo.commit({"x\ny.txt": LEAK_LINE})
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: x\\ny.txt:1\n")


def test_ci_output_sorted(repo: Repo) -> None:
    repo.commit({"z.txt": LEAK_LINE, "b.txt": "Erika Musterfrau\nErika Musterfrau\n"})
    r = ci(repo)
    assert r.stderr == "leak: b.txt:1\nleak: b.txt:2\nleak: z.txt:1\n"


def test_ci_phone_number_in_blob(repo: Repo) -> None:
    repo.commit({"p.txt": "x\nTel: +49 (151) 000-0000\n"})
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: p.txt:2\n")


# ---- L9b


def test_ci_term_in_old_name_of_renamed_file(repo: Repo) -> None:
    repo.commit({"erika-musterfrau.txt": "clean\n"})
    repo.git("mv", "erika-musterfrau.txt", "notes.txt")
    repo.git("commit", "-q", "-m", "rename")
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, f"leak: path of {short(repo.rev('HEAD:notes.txt'))}\n")


def test_ci_term_in_path_of_second_copy_of_seen_blob(repo: Repo) -> None:
    repo.commit({"a.txt": "same\n"})
    repo.commit({"copy-erika-musterfrau.txt": "same\n"})
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, f"leak: path of {short(repo.rev('HEAD:a.txt'))}\n")


def test_ci_blob_size_limit(repo: Repo) -> None:
    repo.commit({"edge.txt": b"x" * 1048576, "big.txt": b"x" * 1048577})
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: big.txt too large\n")


def test_ci_big_blob_does_not_hide_a_later_hit(repo: Repo) -> None:
    repo.commit({"a.txt": b"x" * 1048577, "z.txt": LEAK_LINE})
    r = ci(repo)
    assert r.stderr == "leak: a.txt too large\nleak: z.txt:1\n"


# ---- L4c


def test_ci_digit_run_limit(repo: Repo) -> None:
    repo.commit({"ok.txt": "7" * 4096 + "\n", "long.txt": "7" * 4097 + "\n"})
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: long.txt digit run too long\n")
    r = ci(repo, env={"MOSS_PR_TITLE": "7" * 4097})
    assert "leak: pr title digit run too long\n" in r.stderr
    repo.commit({"b.txt": "1\n"}, "7" * 4097)
    assert re.search(r"leak: commit [0-9a-f]{12} message digit run too long\n", ci(repo).stderr)


def test_ci_digit_run_limit_boundary(repo: Repo) -> None:
    repo.commit({"ok.txt": "7" * 4096 + "\n"})
    r = ci(repo)
    assert (r.returncode, r.stderr) == (0, "")


# ---- L10


def test_ci_reads_objects_not_the_working_copy(three: Repo) -> None:
    three.write({"untracked.txt": LEAK_LINE})
    assert ci(three).returncode == 0
    three.write({"a.txt": LEAK_LINE})  # tracked file changed, not committed
    r = ci(three)
    assert (r.returncode, r.stderr) == (0, "")


# ---- L11


def test_ci_binary_blob(repo: Repo) -> None:
    repo.commit({"bin.dat": b"abc\x00def " + LEAK_LINE.encode()})
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: bin.dat binary\n")


def test_ci_gitlink(repo: Repo) -> None:
    repo.commit({"a.txt": "x\n"})
    repo.git("update-index", "--add", "--cacheinfo", f"160000,{repo.rev('HEAD')},sub")
    repo.git("commit", "-q", "-m", "gitlink")
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: sub submodule\n")


def test_ci_symlink_blob_is_text(repo: Repo) -> None:
    repo.write({"a.txt": "x\n"})
    os.symlink("Erika Musterfrau", repo.root / "ln")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "link")
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: ln:1\n")


# ---- L12


def test_no_key_or_hashes(three: Repo) -> None:
    expected = (2, "", "moss-leakcheck: leak list unavailable\n")
    for env in ({"MOSS_LEAK_KEY": ""}, {"MOSS_LEAK_HASHES": ""}, {"MOSS_LEAK_HASHES": "  "}):
        r = three.run("ci", env=env)
        assert (r.returncode, r.stdout, r.stderr) == expected
    r = three.run("ci", secrets=False)
    assert (r.returncode, r.stdout, r.stderr) == expected


CHECK_FAILED = (2, "", "moss-leakcheck: check failed\n")


def test_git_not_on_path(three: Repo, tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    r = ci(three, env={"PATH": str(empty)})
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


def test_outside_a_git_repo(repo: Repo, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    env = {"GIT_CEILING_DIRECTORIES": str(tmp_path)}
    r = repo.run("ci", cwd=outside, env=env)
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED
    r = repo.run("staged", cwd=outside, env=env)
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


def test_empty_repo(repo: Repo) -> None:
    r = ci(repo)  # no commit yet: git log fails
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


def test_cat_file_fails(three: Repo, tmp_path: Path) -> None:
    r = ci(three, env=fake_git(tmp_path / "bin", "cat-file", "exit 1"))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


@pytest.mark.parametrize(
    "script",
    [
        "printf '0000000000000000000000000000000000000000 missing\\n'; exit 0",  # object missing
        "read x; printf '%s blob nope\\n' $x; exit 0",  # size is not a number
        "while read x; do printf 'x tree 3\\nabc\\n'; done",  # answers for another object
        "read x; printf '%s blob 5\\nab\\n' $x; exit 0",  # short content
        "while read x; do printf '%s tree 2\\nabX' $x; done",  # no newline after content
        "read x; printf '%s blob 2000000\\nab' $x; exit 0",  # short oversized content
        "exit 0",  # exits without answering
    ],
)
def test_cat_file_bad_answers(three: Repo, tmp_path: Path, script: str) -> None:
    r = ci(three, env=fake_git(tmp_path / "bin", "cat-file", script))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


def test_cat_file_fails_after_answering(three: Repo, tmp_path: Path) -> None:
    real = shutil.which("git")
    r = ci(three, env=fake_git(tmp_path / "bin", "cat-file", f'{real} "$@"; exit 3'))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


@pytest.mark.parametrize(
    ("sub", "script"),
    [
        ("log", "printf 'garbage\\0'"),
        ("log", "exit 1"),
        ("rev-list", "echo 'not an id'"),
        ("rev-list", "exit 1"),
        ("for-each-ref", "printf 'a\\0'"),
        ("for-each-ref", "printf 'nothex\\0body\\0\\n'"),
        ("for-each-ref", "exit 1"),
        ("diff", "printf ':100644 100644 aaaa bbbb M\\0'"),
    ],
)
def test_other_git_failures(three: Repo, tmp_path: Path, sub: str, script: str) -> None:
    r = three.run("staged" if sub == "diff" else "ci", env=fake_git(tmp_path / "bin", sub, script))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


def test_second_log_unparsable(three: Repo, tmp_path: Path) -> None:
    script = 'case "$*" in *%H*) printf "x\\0"; exit 0 ;; esac'
    r = ci(three, env=fake_git(tmp_path / "bin", "log", script))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


def test_unexpected_exception_is_check_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(*args: object) -> None:
        raise RuntimeError("secret detail")

    for name in ("MOSS_LEAK_KEY", "MOSS_LEAK_HASHES"):
        monkeypatch.setenv(name, SECRET_ENV[name])
    monkeypatch.setattr(leakcheck, "scan_ci", boom)
    assert leakcheck.main(["ci"]) == 2
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "moss-leakcheck: check failed\n")


def test_usage_errors(repo: Repo) -> None:
    for args in ([], ["nope"], ["msg"], ["ci", "--bogus"]):
        r = repo.run(*args)
        assert r.returncode == 2
        assert r.stdout == ""


def test_env_file_option(three: Repo, tmp_path: Path) -> None:
    env_file = tmp_path / "leak.env"
    env_file.write_text(f"MOSS_LEAK_KEY={KEY}\nMOSS_LEAK_HASHES={' '.join(HASHES)}\n")
    env_file.chmod(0o600)
    three.write({"n.txt": LEAK_LINE})
    three.git("add", "-A")
    r = three.run("staged", "--env-file", str(env_file), secrets=False)
    assert (r.returncode, r.stderr) == (1, "leak: n.txt:1\n")
    env_file.chmod(0o644)
    r = three.run("staged", "--env-file", str(env_file), secrets=False)
    assert (r.returncode, r.stdout, r.stderr) == (2, "", "moss-leakcheck: leak list unavailable\n")


# ---- L13


def test_staged_blob_with_clean_working_copy(three: Repo) -> None:
    three.write({"n.txt": f"x\n{LEAK_LINE}"})
    three.git("add", "n.txt")
    three.write({"n.txt": "clean now\n"})
    r = three.run("staged")
    assert (r.returncode, r.stdout, r.stderr) == (1, "", "leak: n.txt:2\n")


def test_staged_term_only_in_working_copy(three: Repo) -> None:
    three.write({"a.txt": LEAK_LINE})
    assert three.run("staged").returncode == 0
    three.write({"u.txt": LEAK_LINE})
    assert three.run("staged").returncode == 0
    three.git("add", "-N", "u.txt")  # intent to add: the index holds the empty blob, not the content
    r = three.run("staged")
    assert (r.returncode, r.stderr) == (0, "")


def test_staged_nothing_staged(three: Repo) -> None:
    r = three.run("staged")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_staged_in_a_repo_without_commits(repo: Repo) -> None:
    repo.write({"n.txt": LEAK_LINE})
    repo.git("add", "-A")
    r = repo.run("staged")
    assert (r.returncode, r.stderr) == (1, "leak: n.txt:1\n")


def test_staged_space_and_umlaut_paths(three: Repo) -> None:
    three.write({"a b.txt": LEAK_LINE, "ü.txt": "x\n" + LEAK_LINE})
    three.git("add", "-A")
    r = three.run("staged")
    assert (r.returncode, r.stderr) == (1, "leak: a b.txt:1\nleak: ü.txt:2\n")


def test_staged_symlink_target(three: Repo) -> None:
    os.symlink("Erika Musterfrau", three.root / "ln")
    three.git("add", "-A")
    r = three.run("staged")
    assert (r.returncode, r.stderr) == (1, "leak: ln:1\n")


def test_staged_gitlink(three: Repo) -> None:
    three.git("update-index", "--add", "--cacheinfo", f"160000,{three.rev('HEAD')},sub")
    r = three.run("staged")
    assert (r.returncode, r.stderr) == (1, "leak: sub submodule\n")


def test_staged_path_with_term(three: Repo) -> None:
    three.write({"erika-musterfrau.txt": "clean\n"})
    three.git("add", "-A")
    r = three.run("staged")
    assert (r.returncode, r.stderr) == (1, f"leak: path of {short(three.rev(':erika-musterfrau.txt'))}\n")


def test_staged_binary_and_big(three: Repo) -> None:
    three.write({"bin.dat": b"\x00", "big.txt": b"x" * 1048577})
    three.git("add", "-A")
    r = three.run("staged")
    assert r.stderr == "leak: big.txt too large\nleak: bin.dat binary\n"


def test_staged_added_and_modified_files(three: Repo) -> None:
    three.write({"new.txt": LEAK_LINE})
    three.git("add", "-A")
    assert three.run("staged").stderr == "leak: new.txt:1\n"
    three.write({"a.txt": f"one\nthree\n{LEAK_LINE}"})
    three.git("add", "a.txt")
    assert three.run("staged").stderr == "leak: a.txt:3\nleak: new.txt:1\n"


def test_staged_deleted_file_is_not_checked(repo: Repo) -> None:
    repo.commit({"a.txt": "one\n", "leaky.txt": LEAK_LINE})
    repo.git("rm", "-q", "leaky.txt")
    r = repo.run("staged")
    assert (r.returncode, r.stderr) == (0, "")


def test_staged_rename_is_checked(repo: Repo) -> None:
    repo.commit({"a.txt": "one\n", "old.txt": "x\n" + LEAK_LINE + "y\nz\nw\n"})
    repo.git("mv", "old.txt", "new.txt")
    r = repo.run("staged")
    assert (r.returncode, r.stderr) == (1, "leak: new.txt:2\n")


def test_staged_rename_with_term_in_the_old_name(repo: Repo) -> None:
    repo.commit({"a.txt": "one\n", "erika-musterfrau.txt": "x\ny\nz\nw\nv\n"})
    repo.git("mv", "erika-musterfrau.txt", "new.txt")
    assert "R100" in repo.git("diff", "--cached", "--raw", "--no-abbrev")
    r = repo.run("staged")
    assert (r.returncode, r.stderr) == (1, f"leak: path of {short(repo.rev(':new.txt'))}\n")


def test_staged_copy_is_checked(repo: Repo) -> None:
    repo.git("config", "diff.renames", "copies")
    original = "".join(f"line {n}\n" for n in range(20))
    repo.commit({"a.txt": original})
    repo.write({"a.txt": original + "changed\n", "b.txt": original + LEAK_LINE})
    repo.git("add", "-A")
    assert re.search(r" C\d+\t", repo.git("diff", "--cached", "--raw", "--no-abbrev"))
    r = repo.run("staged")
    assert (r.returncode, r.stderr) == (1, "leak: b.txt:21\n")


# ---- L14


def test_msg_with_term(repo: Repo, tmp_path: Path) -> None:
    f = tmp_path / "COMMIT_EDITMSG"
    f.write_text("subject\n\nabout Erika Musterfrau\n")
    r = repo.run("msg", str(f))
    assert (r.returncode, r.stdout, r.stderr) == (1, "", "leak: commit message\n")
    f.write_text("subject\n\nabout a thing\n# Please enter the commit message\n")
    r = repo.run("msg", str(f))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_msg_phone_digits_long_run_and_stdin(repo: Repo, tmp_path: Path) -> None:
    f = tmp_path / "m"
    f.write_text("call 0151 0000000 now\n")
    assert repo.run("msg", str(f)).stderr == "leak: commit message\n"
    f.write_text("7" * 4097 + "\n")
    assert repo.run("msg", str(f)).stderr == "leak: commit message digit run too long\n"
    r = repo.run("msg", "/dev/stdin", data=b"Erika Musterfrau\n")
    assert (r.returncode, r.stderr) == (1, "leak: commit message\n")


def test_msg_missing_file(repo: Repo, tmp_path: Path) -> None:
    r = repo.run("msg", str(tmp_path / "none"))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


# ---- L16 and new-key


def test_hash_digests_sorted_and_deduplicated(repo: Repo) -> None:
    data = b"Erika Musterfrau\n+49 151 0000000\n\nErika Musterfrau\n0151 0000000\n"
    r = repo.run("hash", data=data, outputs_digests=True)
    assert (r.returncode, r.stderr) == (0, "")
    assert r.stdout.splitlines() == HASHES
    assert r.stdout == "".join(f"{h}\n" for h in sorted(HASHES))
    assert len(r.stdout.splitlines()) == 2


def test_hash_crlf_and_empty(repo: Repo) -> None:
    r = repo.run("hash", data=b"Erika Musterfrau\r\n\r\n", outputs_digests=True)
    assert r.stdout == f"{leakcheck.digest(bytes.fromhex(KEY), TERM)}\n"
    r = repo.run("hash", data=b"", outputs_digests=True)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_hash_bad_term_names_the_line_only(repo: Repo) -> None:
    r = repo.run("hash", data=b"Erika Musterfrau\n\na b c d\n")
    assert (r.returncode, r.stdout, r.stderr) == (2, "", "moss-leakcheck: term invalid on line 3\n")
    r = repo.run("hash", data=b"0123456\n")
    assert r.stderr == "moss-leakcheck: term invalid on line 1\n"


def test_hash_needs_only_the_key(repo: Repo) -> None:
    r = repo.run("hash", env={"MOSS_LEAK_HASHES": ""}, data=b"x\n", outputs_digests=True)
    assert r.returncode == 0
    r = repo.run("hash", secrets=False, data=b"x\n")
    assert (r.returncode, r.stderr) == (2, "moss-leakcheck: leak list unavailable\n")
    r = repo.run("hash", data=b"\xff\n")
    assert (r.returncode, r.stderr) == (2, "moss-leakcheck: check failed\n")


def test_hash_matches_what_ci_compares(repo: Repo) -> None:
    key = bytes.fromhex(KEY)
    assert HASHES == sorted({leakcheck.digest(key, leakcheck.normalize_term(t)) for t in (TERM, PHONE)})


def test_new_key(repo: Repo) -> None:
    first = repo.run("new-key", secrets=False)
    second = repo.run("new-key", secrets=False)
    assert re.fullmatch(r"[0-9a-f]{64}\n", first.stdout)
    assert first.stdout != second.stdout
    assert (first.returncode, first.stderr) == (0, "")


# ---- round 2: sha-256 repos, encodings, merges, config, parser strictness


def test_ci_sha256_repo(tmp_path: Path) -> None:
    repo = Repo(tmp_path, object_format="sha256")
    repo.commit({"a.txt": "one\n"}, "first")
    repo.git("tag", "-a", "v1", "-m", "release")
    r = ci(repo)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    sha = repo.commit({"n.txt": LEAK_LINE}, "second")
    assert len(sha) == 64
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: n.txt:1\n")
    repo.write({"s.txt": "x\n" + LEAK_LINE})
    repo.git("add", "-A")
    assert repo.run("staged").stderr == "leak: s.txt:2\n"


def test_ci_empty_commit_only(repo: Repo) -> None:
    repo.commit({}, "nothing")
    r = ci(repo)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_ci_log_show_root_off(repo: Repo) -> None:
    repo.git("config", "log.showRoot", "false")
    repo.commit({"a.txt": LEAK_LINE})
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: a.txt:1\n")


def test_ci_file_added_only_by_a_merge(repo: Repo) -> None:
    repo.commit({"a.txt": "one\n"})
    repo.git("checkout", "-q", "-b", "side")
    repo.commit({"s.txt": "side\n"})
    repo.git("checkout", "-q", "main")
    repo.commit({"m.txt": "main\n"})
    repo.git("merge", "-q", "--no-ff", "--no-commit", "side")
    repo.write({"evil.txt": LEAK_LINE})
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "merge with an extra file")
    r = ci(repo)
    assert (r.returncode, r.stderr) == (1, "leak: evil.txt:1\n")


def test_one_blob_two_modes_is_named_by_path_order(repo: Repo) -> None:
    repo.write({"b.txt": LEAK_LINE, "a.txt": LEAK_LINE})
    (repo.root / "a.txt").chmod(0o755)
    repo.git("add", "-A")
    assert repo.run("staged").stderr == "leak: a.txt:1\n"
    repo.git("commit", "-q", "-m", "two modes")
    assert ci(repo).stderr == "leak: a.txt:1\n"


def umlaut_env() -> dict[str, str]:
    """A term with an umlaut spelling: a text decoded as UTF-8 hits, one decoded as latin-1 or ascii does not."""
    return extra_hashes("erika muller")


def test_ci_umlaut_term_in_every_text_source(repo: Repo) -> None:
    env = umlaut_env()
    repo.commit({"erika-müller.txt": "clean\n", "b.txt": "Erika Müller\n"}, "about Erika Müller")
    repo.git("tag", "-a", "v1", "-m", "for Erika Müller")
    lines = ci(repo, env=env).stderr.splitlines()
    assert "leak: b.txt:1" in lines
    assert any(re.fullmatch(r"leak: commit [0-9a-f]{12} message", line) for line in lines)
    assert any(re.fullmatch(r"leak: tag [0-9a-f]{12}", line) for line in lines)
    assert any(re.fullmatch(r"leak: path of [0-9a-f]{12}", line) for line in lines)
    assert len(lines) == 4
    ident = repo.commit({"c.txt": "c\n"}, "c", env={"GIT_AUTHOR_NAME": "Erika Müller"})
    assert f"leak: commit {short(ident)} author" in ci(repo, env=env).stderr


def test_msg_umlaut_term_and_invalid_bytes(repo: Repo, tmp_path: Path) -> None:
    f = tmp_path / "m"
    f.write_bytes("about Erika Müller\n".encode())
    assert repo.run("msg", str(f), env=umlaut_env()).stderr == "leak: commit message\n"
    f.write_bytes(b"\xff\xfe clean message\n")
    r = repo.run("msg", str(f))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    f.write_bytes(b"\xff Erika Musterfrau\n")
    assert repo.run("msg", str(f)).stderr == "leak: commit message\n"


def surrogate(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def test_ci_invalid_utf8_everywhere_is_not_a_failure(repo: Repo) -> None:
    repo.write({"a.txt": b"\xff\xfe clean\n"})
    repo.git("add", "-A")
    blob = repo.git("hash-object", "-w", "--stdin", data=b"\xfe clean too\n").strip()
    repo.git("update-index", "--add", "--index-info", data=f"100644 {blob}\t".encode() + b"bad\xffname.txt\n")
    repo.git("commit", "-q", "-m", surrogate(b"msg \xff bytes"))
    repo.git("tag", "-a", "v1", "-m", surrogate(b"tag \xff bytes"))
    r = ci(repo)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    repo.write({"b.txt": b"\xff Erika Musterfrau\n"})
    repo.git("add", "-A")
    repo.git("update-index", "--add", "--index-info", data=f"100644 {blob}\t".encode() + b"Erika\xffMusterfrau.txt\n")
    repo.git("commit", "-q", "-m", "second")
    lines = ci(repo).stderr.splitlines()
    assert "leak: b.txt:1" in lines
    assert any(re.fullmatch(r"leak: path of [0-9a-f]{12}", line) for line in lines)


def test_ci_invalid_utf8_path_is_printed_with_the_replacement_character(repo: Repo) -> None:
    blob = repo.git("hash-object", "-w", "--stdin", data=f"x\n{LEAK_LINE}".encode()).strip()
    repo.git("update-index", "--add", "--index-info", data=f"100644 {blob}\t".encode() + b"p\xffq.txt\n")
    repo.git("commit", "-q", "-m", "m")
    assert ci(repo).stderr == "leak: p�q.txt:2\n"


def test_ci_message_with_unit_separator(repo: Repo) -> None:
    repo.commit({"a.txt": "x\n"}, "a\x1fb c\x1f")
    assert ci(repo).returncode == 0
    repo.commit({"b.txt": "y\n"}, "a\x1f Erika Musterfrau \x1fz")
    r = ci(repo)
    assert (r.returncode, r.stderr.count("message")) == (1, 1)


def test_ci_title_defaults_to_nothing_and_message_has_no_extra_text(repo: Repo) -> None:
    repo.commit({"a.txt": "y\n"}, "first musterfrau")
    r = ci(repo, env=extra_hashes("x", "musterfrau x"))  # no title; "musterfrau" ends a message: no hit
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_staged_typechange(repo: Repo) -> None:
    repo.commit({"t.txt": "plain\n", "k.txt": "keep\n"})
    (repo.root / "t.txt").unlink()
    os.symlink("Erika Musterfrau", repo.root / "t.txt")
    repo.git("add", "-A")
    assert "T\tt.txt" in repo.git("diff", "--cached", "--raw")
    r = repo.run("staged")
    assert (r.returncode, r.stderr) == (1, "leak: t.txt:1\n")


def test_staged_unmerged_entries_are_skipped(repo: Repo) -> None:
    repo.commit({"f.txt": "a\n"})
    repo.git("checkout", "-q", "-b", "side")
    repo.commit({"f.txt": "b\n"})
    repo.git("checkout", "-q", "main")
    repo.commit({"f.txt": "c\n"})
    with pytest.raises(subprocess.CalledProcessError):
        repo.git("merge", "side")
    assert "U\tf.txt" in repo.git("diff", "--cached", "--raw", "--diff-filter=U")
    r = repo.run("staged")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_staged_gitlink_to_a_missing_commit(three: Repo) -> None:
    three.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},sub")
    r = three.run("staged")
    assert (r.returncode, r.stderr) == (1, "leak: sub submodule\n")


def test_cat_file_stderr_never_reaches_the_output(three: Repo, tmp_path: Path) -> None:
    r = ci(three, env=fake_git(tmp_path / "bin", "cat-file", "echo 'Erika Musterfrau' >&2; exit 1"))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


A40, B40 = "a" * 40, "b" * 40


def record(
    old: str = A40, new: str = B40, status: str = "A", path: str = "f.txt", modes: str = "100644 100644"
) -> bytes:
    return f":{modes} {old} {new} {status}\0{path}\0".encode()


@pytest.mark.parametrize(
    "extra",
    [
        record(old=A40[:39]),
        record(new=B40[:39]),
        record(old=A40 + "a"),
        record(new=B40 + "b"),
        record(old="a" * 63),
        record(new="b" * 63),
        record(old="a" * 65),
        record(new="b" * 65),
        record(status="Mjunk"),
        record(status="R100"),  # a rename needs two paths
        record(status="C75"),
        f":100644 100644 {A40} {B40}\0f.txt\0".encode(),
        record(modes="10064 100644"),
        record(modes="100644 1006444"),
        record() + b"\0" + record(),  # an empty token between records
        b"junk\0",
    ],
)
def test_raw_log_strictness(three: Repo, tmp_path: Path, extra: bytes) -> None:
    r = ci(three, env=tweak_raw_log(tmp_path / "bin", append=extra))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


def test_raw_log_tweak_helper_is_neutral(three: Repo, tmp_path: Path) -> None:
    r = ci(three, env=tweak_raw_log(tmp_path / "bin"))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_raw_log_status_with_trailing_junk(three: Repo, tmp_path: Path) -> None:
    r = ci(three, env=tweak_raw_log(tmp_path / "bin", replace=(b" A\0", b" Ajunk\0")))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


def test_ci_deleted_file_with_term_in_its_path(repo: Repo) -> None:
    repo.commit({"erika-musterfrau.txt": "clean\n", "k.txt": "keep\n"})
    blob = repo.rev("HEAD:erika-musterfrau.txt")
    repo.git("rm", "-q", "erika-musterfrau.txt")
    repo.git("commit", "-q", "-m", "drop it")
    assert ci(repo).stderr == f"leak: path of {short(blob)}\n"


def test_tag_sha_with_trailing_junk(three: Repo, tmp_path: Path) -> None:
    script = f"printf '{A40}zz\\0body\\0\\n'; exit 0"
    r = ci(three, env=fake_git(tmp_path / "bin", "for-each-ref", script))
    assert (r.returncode, r.stdout, r.stderr) == CHECK_FAILED


def test_usage_text_names_the_program(repo: Repo) -> None:
    for args in ([], ["nope"], ["msg"]):
        r = repo.run(*args)
        assert r.stderr.startswith("usage: moss-leakcheck "), r.stderr


def test_main_returns_its_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    for name in ("MOSS_LEAK_KEY", "MOSS_LEAK_HASHES"):
        monkeypatch.setenv(name, SECRET_ENV[name])
    assert leakcheck.main(["new-key"]) == 0
    monkeypatch.setattr("sys.stdin", types.SimpleNamespace(buffer=io.BytesIO(b"Erika Musterfrau\n")))
    assert leakcheck.main(["hash"]) == 0
    clean, leaky = tmp_path / "clean", tmp_path / "leaky"
    clean.write_text("nothing\n")
    leaky.write_text("Erika Musterfrau\n")
    assert leakcheck.main(["msg", str(clean)]) == 0
    assert leakcheck.main(["msg", str(leaky)]) == 1
    capsys.readouterr()


def test_hash_whitespace_only_lines_are_skipped(repo: Repo) -> None:
    r = repo.run("hash", data=b"Erika Musterfrau\r\n \t \r\n\r\n", outputs_digests=True)
    assert (r.returncode, r.stdout) == (0, f"{leakcheck.digest(bytes.fromhex(KEY), TERM)}\n")


# ---- V1-0, T34 (rows L6, L9): public lists are exempt by content hash, never by path

PUBLIC = "Apfel\nErika Musterfrau\nZaun\n"  # a "public list" that holds a listed term
Check = Callable[..., tuple[int, str]]


def sha256(content: str | bytes) -> str:
    return hashlib.sha256(content.encode() if isinstance(content, str) else content).hexdigest()


@pytest.fixture
def check(repo: Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Check:
    """Run `leakcheck <command>` in this process with the hashes of `public` as the exempt list."""
    monkeypatch.chdir(repo.root)
    for name, value in {**repo.env, **SECRET_ENV}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("MOSS_PR_TITLE", raising=False)

    def call(command: str, *public: str | bytes) -> tuple[int, str]:
        monkeypatch.setattr(leakcheck, "PUBLIC_BLOBS", tuple(sha256(c) for c in public))
        rc = leakcheck.main([command])
        out = capsys.readouterr()
        assert out.out == ""
        return rc, out.err

    return call


def test_public_list_is_silent_in_ci_and_staged(repo: Repo, check: Check) -> None:
    repo.write({"words.txt": PUBLIC})
    repo.git("add", "-A")
    assert check("staged", PUBLIC) == (0, "")
    assert check("staged") == (1, "leak: words.txt:2\n")  # null control: not on the list
    repo.git("commit", "-q", "-m", "words")
    assert check("ci", PUBLIC) == (0, "")
    assert check("ci") == (1, "leak: words.txt:2\n")


@pytest.mark.parametrize(
    "changed",
    [PUBLIC + "\n", PUBLIC[:-1], "a" + PUBLIC[1:], PUBLIC.replace("\n", "\r\n"), f"x\n{LEAK_LINE}"],
    ids=["byte added", "byte removed", "byte changed", "crlf", "other content"],
)
def test_public_list_changed_content_at_the_same_path_is_checked(repo: Repo, check: Check, changed: str) -> None:
    repo.commit({"words.txt": PUBLIC})
    repo.write({"words.txt": changed})
    repo.git("add", "-A")
    assert check("staged", PUBLIC) == (1, "leak: words.txt:2\n")
    repo.git("commit", "-q", "-m", "changed")
    assert check("ci", PUBLIC) == (1, "leak: words.txt:2\n")


def test_public_list_old_version_only_in_history_is_silent(repo: Repo, check: Check) -> None:
    newer = PUBLIC + "Zebra\n"
    repo.commit({"words.txt": PUBLIC})
    repo.commit({"words.txt": newer})
    assert check("ci", PUBLIC, newer) == (0, "")
    assert check("ci", newer) == (1, "leak: words.txt:2\n")  # null control: the old hash was dropped


def test_public_list_one_missing_hash_reports_only_that_file(repo: Repo, check: Check) -> None:
    other = f"Ast\n{LEAK_LINE}"
    repo.commit({"src/words.txt": PUBLIC, "src/other.txt": other})
    assert check("ci", PUBLIC) == (1, "leak: src/other.txt:2\n")
    assert check("ci", PUBLIC, other) == (0, "")


def test_public_list_exempts_only_the_content(repo: Repo, check: Check, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write({"erika-musterfrau.txt": PUBLIC})
    repo.git("add", "-A")
    path_hit = f"leak: path of {short(repo.rev(':erika-musterfrau.txt'))}"
    assert check("staged", PUBLIC) == (1, f"{path_hit}\n")
    repo.git("commit", "-q", "-m", "add Erika Musterfrau", env={"GIT_AUTHOR_NAME": "Erika Musterfrau"})
    repo.git("tag", "-a", "v1", "-m", "for Erika Musterfrau")
    monkeypatch.setenv("MOSS_PR_TITLE", "Add Erika Musterfrau")
    sha, tag = short(repo.rev("HEAD")), short(repo.rev("v1"))
    rc, err = check("ci", PUBLIC)
    assert rc == 1
    assert set(err.splitlines()) == {
        path_hit,
        f"leak: commit {sha} author",
        f"leak: commit {sha} message",
        f"leak: tag {tag}",
        "leak: pr title",
    }


def test_public_list_keeps_the_size_and_binary_limits(repo: Repo, check: Check) -> None:
    big, binary = b"x" * 1048577, b"abc\x00def"
    expected = (1, "leak: big.txt too large\nleak: bin.dat binary\n")
    repo.write({"big.txt": big, "bin.dat": binary})
    repo.git("add", "-A")
    assert check("staged", big, binary) == expected
    repo.git("commit", "-q", "-m", "both")
    assert check("ci", big, binary) == expected


# The guard on the list itself. CI scans every blob reachable from HEAD, so a hash has to stay from the first commit
# that lists it, not only from the merge into main: a hash replaced within a branch would print the line number.
LEAKCHECK = "src/moss/leakcheck.py"
MAIN = "refs/remotes/origin/main"


def listed(source: str) -> set[str]:
    """Every quoted SHA-256 in a leakcheck.py, whatever the list looks like there. No list: empty."""
    return set(re.findall(r"""["']([0-9a-f]{64})["']""", source))


def git_out(missing: str, *args: str) -> bytes:
    try:
        return leakcheck._git(list(args))
    except leakcheck.GitError, OSError:
        pytest.fail(f"PUBLIC_BLOBS guard cannot run: {missing}")


def ever_listed() -> set[str]:
    """The hashes in every version of leakcheck.py reachable from HEAD or origin/main (repo: the current directory)."""
    shallow = git_out("no git, or not a git repository", "rev-parse", "--is-shallow-repository")
    assert shallow == b"false\n", "PUBLIC_BLOBS guard cannot run: the history is shallow, fetch all of it"
    git_out(f"{MAIN} is missing, fetch origin main", "rev-parse", "--verify", f"{MAIN}^{{commit}}")
    # One diff per parent of a merge. It also keeps a side branch that changed nothing in the end: a plain path log
    # leaves that one out.
    options = "--diff-merges=separate --root --raw --no-renames --no-abbrev -z --format=".split()
    log = git_out("git log failed", "-c", "log.follow=false", "log", *options, "HEAD", MAIN, "--", LEAKCHECK)
    found: set[str] = set()
    with leakcheck._Objects() as objects:
        for oid in {oid for _, oid, _ in leakcheck._raw_entries(log)}:
            kind, data = objects.get(oid)
            assert (kind, data is None) == (b"blob", False)
            found |= listed((data or b"").decode("utf-8", "replace"))
    return found


def test_public_blobs_are_sha256_literals_without_duplicates() -> None:
    own = leakcheck.PUBLIC_BLOBS
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in own)
    assert len(set(own)) == len(own)
    assert listed(Path(leakcheck.__file__).read_text(encoding="utf-8")) == set(own)  # the reader sees the real list
    assert listed(f"PUBLIC_BLOBS = frozenset({{'{sha256('a')}', \"{sha256('b')}\"}})") == {sha256("a"), sha256("b")}


def test_public_blobs_only_grow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(Path(__file__).resolve().parent.parent)
    gone = ever_listed() - set(leakcheck.PUBLIC_BLOBS)
    assert not gone, "hashes were on the list in an earlier commit or on origin/main: put them back (merge main first)"


V1, V2 = sha256(PUBLIC), sha256(PUBLIC + "Zebra\n")


def with_list(*hashes: str) -> dict[str, str | bytes]:
    return {LEAKCHECK: "PUBLIC_BLOBS = (\n" + "".join(f'    "{h}",\n' for h in hashes) + ")\n"}


@pytest.fixture
def part(repo: Repo, check: Check) -> Repo:
    """A repo whose origin/main has a leakcheck.py without the list; HEAD is on a branch. `check` sets cwd and env."""
    repo.commit({LEAKCHECK: "X = 1\n"}, "base")
    repo.git("update-ref", MAIN, "HEAD")
    repo.git("checkout", "-q", "-b", "part")
    return repo


def test_guard_sees_a_hash_replaced_within_the_branch(part: Repo, check: Check) -> None:
    assert ever_listed() == set()  # versions without the list
    part.commit({"words.txt": PUBLIC, **with_list(V1)}, "words v1")
    part.commit({"words.txt": PUBLIC + "Zebra\n", **with_list(V2)}, "words v2, first hash replaced")
    assert ever_listed() == {V1, V2}
    assert check("ci", PUBLIC + "Zebra\n") == (1, "leak: words.txt:2\n")  # what the guard has to stop


def test_guard_sees_a_hash_dropped_on_a_merged_side_branch(part: Repo) -> None:
    part.git("checkout", "-q", "-b", "side")
    part.commit(with_list(V1), "listed")
    part.commit({LEAKCHECK: "X = 1\n"}, "dropped: the side branch changes nothing in the end")
    part.git("checkout", "-q", "part")
    part.commit({"a.txt": "a\n"}, "part goes on")
    part.git("merge", "-q", "--no-ff", "side", "-m", "merge side")
    assert ever_listed() == {V1}


def test_guard_sees_a_hash_that_only_a_merge_commit_listed(part: Repo) -> None:
    part.git("checkout", "-q", "-b", "side")
    part.commit({"s.txt": "s\n"}, "side")
    part.git("checkout", "-q", "part")
    part.commit({"a.txt": "a\n"}, "part goes on")
    part.git("merge", "-q", "--no-ff", "--no-commit", "side")
    part.commit(with_list(V1), "merge with an edit")
    part.commit({LEAKCHECK: "X = 1\n"}, "dropped")
    assert ever_listed() == {V1}


def test_guard_sees_a_hash_that_only_origin_main_has(part: Repo) -> None:
    part.git("checkout", "-q", "main")
    part.commit(with_list(V1), "listed on main")
    part.git("update-ref", MAIN, "HEAD")
    part.git("checkout", "-q", "part")
    assert ever_listed() == {V1}


def test_guard_says_what_is_missing(part: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    part.git("update-ref", "-d", MAIN)
    with pytest.raises(pytest.fail.Exception, match="refs/remotes/origin/main is missing"):
        ever_listed()
    part.git("update-ref", MAIN, "HEAD")
    (part.root / ".git/shallow").write_text(part.rev("HEAD") + "\n")
    with pytest.raises(AssertionError, match="history is shallow"):
        ever_listed()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.chdir(part.home)
    with pytest.raises(pytest.fail.Exception, match="not a git repository"):
        ever_listed()
    monkeypatch.setenv("PATH", str(part.home))
    with pytest.raises(pytest.fail.Exception, match="no git"):
        ever_listed()
