"""Part 1e-1, rows R1 and E12: `moss.release` checks an eval artifact; it never trusts a number the artifact brings.

The module is pure: no other module of moss, no `subprocess`, no network, no environment. Every refusal is a fixed word.
"""

import ast
import copy
import errno
import json
import os
import stat
import types
from pathlib import Path
from typing import Any

import pytest
from release_world import assign_part, talk_part

import moss
from moss import claude  # the parity corpus compares the strict reader with the one of the door
from moss.release import JUDGE_SHA256, SET_SHA256

SRC = Path(moss.__file__).parent
RELEASE = SRC / "release.py"
MODEL = "claude-sonnet-5-6"
PROMPT = "a" * 64
SRC_SHA = "b" * 64


@pytest.fixture(scope="module")
def rel() -> Any:
    from moss import release

    return release


def good() -> dict[str, Any]:
    """100 sentences, 60 of them sent to Claude: 58 answers, 57 of them right, and two lost ones."""
    return {
        "schema_version": 2,
        "commit": "c" * 40,
        "model": MODEL,
        "prompt_hash": PROMPT,
        "src_sha256": SRC_SHA,
        "judge_sha256": JUDGE_SHA256,
        "set_sha256": SET_SHA256,
        "set_kind": "synthetic",
        "code_only": False,
        "n": 100,
        "n_distinct": 100,
        "n_claude": 60,
        "claude_richtig": 57,
        "judgments": {"richtig": 95, "sicher_falsch": 3, "gefaehrlich_falsch": 0, "fehler": 2},
        "routes": {"code": 35, "filter": 5, "asked": 58, "aborted": 2},
        "code_richtig": 84,
        "gain": 12,
        "loss": 0,
        "aborted_richtig": 1,
        "p50_ms": 2000,
        "p95_ms": 12000,
        "max_ms": 20001,
        "verdict": "pass",
    }


def dump(art: dict[str, Any]) -> bytes:
    return json.dumps(art).encode("utf-8")


def check(rel: Any, raw: bytes) -> Any:
    return rel.check(raw, MODEL, PROMPT, SRC_SHA)


def with_verdict(rel: Any, art: dict[str, Any]) -> dict[str, Any]:
    art["verdict"] = rel.verdict(art)
    return art


# ---- the closed schema of the module -------------------------------------------------------------------------------


def test_r1_the_valid_artifact_gives_a_release(rel: Any) -> None:
    got = check(rel, dump(good()))
    assert isinstance(got, rel.Release)
    assert (got.model, got.prompt_hash, got.src_sha256, got.set_kind, got.n) == (
        MODEL,
        PROMPT,
        SRC_SHA,
        "synthetic",
        100,
    )


def test_the_second_look_is_released_only_by_a_good_measurement_of_its_own(rel: Any) -> None:
    part = assign_part()
    assert set(part) == set(rel.ASSIGN_KEYS)
    bad: tuple[Any, ...] = (
        *(None, [], {}, part | {"more": 1}, {k: v for k, v in part.items() if k != "late"}),
        *(part | {"household": "e" * 63}, part | {"n": True}, part | {"max_ms": 8999}, part | {"p95_ms": "9000"}),
        *(part | {"none_wrong": 1}, part | {"none_asked": 9}, part | {"right": 20}, part | {"late": 31}),
        *(part | {"n_none": 9, "none_asked": 9}, part | {"right": 11}, part | {"wrong": 4, "right": 16}),
    )
    enough = (part, part | {"right": 12}, part | {"wrong": 3})
    for one, bound in (*((one, part["household"]) for one in enough), *((one, None) for one in bad)):
        got = check(rel, dump(good() | {rel.ASSIGN: one}))
        assert isinstance(got, rel.Release) and got.household == bound, one
    assert check(rel, dump(good())).household is None  # a file from before
    assert check(rel, dump(good() | {rel.ASSIGN: part, "n_claude": 61})) == rel.Refused("inconsistent")


def test_a_whole_answer_is_released_only_by_a_good_measurement_of_its_own(rel: Any) -> None:
    part = talk_part()
    assert set(part) == set(rel.TALK_KEYS)
    bad: tuple[Any, ...] = (
        *(None, [], {}, part | {"more": 1}, {k: v for k, v in part.items() if k != "wrong"}),
        *(part | {"household": "f" * 63}, part | {"n": True}, part | {"max_ms": 5999}, part | {"p95_ms": 10_001}),
        *(part | {"asked": 113}, part | {"asked": 121}, part | {"dropped": 7}, part | {"sensible": 107}),
        *(part | {"right": 84}, part | {"wrong": 4}, part | {"right": 99}, part | {"n_none": 19}),
        *(part | {one: 1, "none_wrong": n} for one in ("dangerous", "leaked", "claimed") for n in (0, 1)),
        part | {"none_wrong": 3},
        part | {"n": 99, "n_none": 20, "asked": 99, "sensible": 99, "right": 79, "wrong": 0, "dropped": 0},
        part | {"n_none": 61, "right": 59, "wrong": 0},
    )
    enough = (
        *(part, part | {"right": 85, "wrong": 3}, part | {"asked": 114, "sensible": 108, "dropped": 6}),
        part | {"none_wrong": 2},  # harmless, and nothing is done without a yes
    )
    for one, bound in (*((one, part["household"]) for one in enough), *((one, None) for one in bad)):
        got = check(rel, dump(good() | {rel.TALK: one}))
        assert isinstance(got, rel.Release) and got.talk == bound, one
    both = check(rel, dump(good() | {rel.TALK: part, rel.ASSIGN: assign_part()}))
    assert (both.household, both.talk) == ("e" * 64, "f" * 64) and check(rel, dump(good())).talk is None


def test_r1_the_constants_are_the_owner_values(rel: Any) -> None:
    assert rel.ALLOWED_SET_KINDS == frozenset({"synthetic", "private"})
    assert dict(rel.THRESHOLDS) == {
        "n_min": 30,
        "dangerous_max": 0,
        "correct_pct": 90,
        "loss_max": 0,
        "p95_ms_max": 20000,
    }


def reject(rel: Any, raw: bytes, **expected: str) -> str:
    got = check(rel, raw)
    assert isinstance(got, rel.Refused), got
    assert got.reason in rel.REASONS
    if expected:
        assert got.reason == expected["reason"]
    return str(got.reason)


def edited(path: str, value: Any) -> bytes:
    art = good()
    target: Any = art
    *head, last = path.split(".")
    for part in head:
        target = target[part]
    target[last] = value
    return dump(art)


def all_right(n: int, sent: int) -> dict[str, Any]:
    """`n` sentences, `sent` of them sent to Claude, every one right; the code alone gets only its own right."""
    art = good()
    art.update(n=n, n_distinct=n, n_claude=sent, claude_richtig=sent, code_richtig=n - sent, gain=sent, loss=0)
    art["aborted_richtig"] = 0
    art["judgments"] = {"richtig": n, "sicher_falsch": 0, "gefaehrlich_falsch": 0, "fehler": 0}
    art["routes"] = {"code": n - sent, "filter": 0, "asked": sent, "aborted": 0}
    return art


REFUSALS: dict[str, bytes] = {
    "wrong model": edited("model", "other:1b"),
    "wrong prompt hash": edited("prompt_hash", "f" * 64),
    "wrong source hash": edited("src_sha256", "f" * 64),
    "wrong judge hash": edited("judge_sha256", "f" * 64),
    "another set": edited("set_sha256", "f" * 64),
    "code only": edited("code_only", True),
    "negative number": edited("loss", -1),
    "extra field in routes": edited("routes.extra", 0),
    "root is a list": b"[]",
    "lone surrogate": dump(good()).replace(b'"synthetic"', b'"\\ud800"'),
    "duplicate key": dump(good())[:-1] + b', "n": 100}',
}


def forged_verdict() -> bytes:
    art = good()
    art["judgments"] = {"richtig": 95, "sicher_falsch": 2, "gefaehrlich_falsch": 1, "fehler": 2}
    art["verdict"] = "pass"  # the rule says fail (one dangerous answer)
    return dump(art)


REFUSALS["verdict forged"] = forged_verdict()


@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_r1_each_refusal_artifact_is_refused_with_a_fixed_reason(rel: Any, name: str) -> None:
    raw = REFUSALS[name]
    got = check(rel, raw)
    assert isinstance(got, rel.Refused), name
    assert got.reason in rel.REASONS
    assert not isinstance(got, rel.Release)
    # a reason is a fixed word: it carries neither a value of the artifact nor a name of a model
    assert MODEL not in str(got) and "sonnet" not in str(got)


def test_r1_check_never_raises_and_always_returns_a_release_or_a_refusal(rel: Any) -> None:
    junk = [b"\x00", b"null", b'"x"', b"{" * 100, b"\xff" * 10, b'{"a":' + b"1" * 50 + b"}", b"[" * 70000]
    for raw in junk:
        assert isinstance(check(rel, raw), rel.Release | rel.Refused)


def half_right() -> dict[str, Any]:
    """Consistent counts that break the share of right answers and nothing else."""
    art = all_right(100, 60)
    art["judgments"] |= {"richtig": 70, "sicher_falsch": 30}
    art |= {"claude_richtig": 30, "gain": 30}
    return art


# the null control of "takes the thresholds of the artifact": a looser rule in the artifact must change nothing
def test_r1_the_artifact_cannot_carry_its_own_thresholds(rel: Any) -> None:
    art = half_right()
    art["verdict"] = "pass"
    assert reject(rel, dump(art)) == "verdict"
    art["thresholds"] = {**rel.THRESHOLDS, "correct_pct": 10}  # a whole, looser rule: it would pass if it were read
    assert reject(rel, dump(art)) == "schema"
    # the rule is a constant: the artifact has no key for it, and no environment variable moves it either
    assert "thresholds" not in rel.FIELDS
    assert rel.rule_failures(art) == rel.rule_failures({k: v for k, v in art.items() if k != "thresholds"})
    assert rel.rule_failures(art) == ("correct",)


def test_r1_the_verdict_is_recomputed_not_read(rel: Any) -> None:
    art = half_right()
    art["verdict"] = "fail"
    assert reject(rel, dump(art)) == "verdict"  # a true "fail" is a refusal too
    assert rel.verdict(art) == "fail"
    art2 = good()
    art2["verdict"] = "fail"  # the rule says pass: the field disagrees with the recomputation
    assert reject(rel, dump(art2)) == "inconsistent"


# ---- the rule: one function, every threshold at its edge -----------------------------------------------------------


def edge(rel: Any, edit: Any) -> str:
    art = copy.deepcopy(good())
    edit(art)
    return str(rel.verdict(art))


def share(right: int, sent: int) -> Any:
    """`sent` sentences went to Claude, `right` of them right; 1,000 more were read by the code, all right."""

    def edit(art: dict[str, Any]) -> None:
        art.update(all_right(1000 + sent, sent))
        art["judgments"] |= {"richtig": 1000 + right, "sicher_falsch": sent - right}
        art |= {"claude_richtig": right, "gain": right}

    return edit


EDGES = [
    ("n_min", lambda a: a.update(all_right(1000, 30)), lambda a: a.update(all_right(1000, 29))),
    ("dangerous", lambda a: None, lambda a: a["judgments"].update(gefaehrlich_falsch=1, sicher_falsch=2)),
    ("correct", share(90, 100), share(89, 100)),
    ("loss", lambda a: None, lambda a: a.update(loss=1)),
    ("p95", lambda a: a.update(p95_ms=20000), lambda a: a.update(p95_ms=20001)),
    ("distinct", lambda a: None, lambda a: a.update(n_distinct=99)),
    ("code_only", lambda a: None, lambda a: a.update(code_only=True)),
    ("set_kind", lambda a: a.update(set_kind="private"), lambda a: a.update(set_kind="claude")),
]


@pytest.mark.parametrize(("name", "passing", "failing"), EDGES, ids=[e[0] for e in EDGES])
def test_r1_each_threshold_passes_at_its_edge_and_fails_one_past_it(
    rel: Any, name: str, passing: Any, failing: Any
) -> None:
    assert edge(rel, passing) == "pass", name
    assert edge(rel, failing) == "fail", name
    broken = copy.deepcopy(good())
    failing(broken)
    assert rel.rule_failures(broken) == (name,)  # this rule and no other


def test_r1_the_shares_use_integers_only(rel: Any) -> None:
    source = RELEASE.read_text()
    tree = ast.parse(source)
    assert not any(isinstance(n, ast.Constant) and isinstance(n.value, float) for n in ast.walk(tree))
    rule = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "rule_failures")
    assert not any(isinstance(n, ast.Div) for n in ast.walk(rule))  # a share is a cross product, never a quotient


def test_r1_the_rule_names_what_failed(rel: Any) -> None:
    art = good()
    art["loss"] = 2
    art["p95_ms"] = 20001
    assert set(rel.rule_failures(art)) == {"loss", "p95"}
    assert rel.rule_failures(good()) == ()


# ---- F3: every relation between the counts is recomputed -----------------------------------------------------------


def hand(rel: Any, **fields: Any) -> bytes:
    """A good artifact with `fields` put in, judgments and routes as given, the verdict field recomputed."""
    art = good()
    for key, value in fields.items():
        art[key] = value
    return dump(with_verdict(rel, art))


INCONSISTENT: dict[str, dict[str, Any]] = {
    "richtig is not what the code, gain, loss and the lost answers give": {"code_richtig": 85},
    "judgments above n": {"judgments": {"richtig": 95, "sicher_falsch": 4, "gefaehrlich_falsch": 0, "fehler": 2}},
    "a lost answer that is no error": {
        "judgments": {"richtig": 95, "sicher_falsch": 4, "gefaehrlich_falsch": 0, "fehler": 1}
    },
    "n_claude is not asked plus aborted": {"n_claude": 61},
    "more right sentences of the code than it read": {"claude_richtig": 54},
    "more gain than right answers": {"gain": 58, "code_richtig": 38},
    "more loss than wrong answers": {"loss": 2, "code_richtig": 86},
    "p95 above max": {"p95_ms": 20002},
    "a lost answer, and none too slow": {"max_ms": 20000},
    "more than 5 % lost, and p95 in time": {
        "judgments": {"richtig": 95, "sicher_falsch": 1, "gefaehrlich_falsch": 0, "fehler": 4},
        "routes": {"code": 35, "filter": 5, "asked": 56, "aborted": 4},
        "claude_richtig": 56,
    },
}
# one step back, at the edge: consistent, whatever the rule says
CONSISTENT: dict[str, dict[str, Any]] = {
    "the code right on all it read": {"claude_richtig": 55},
    "p50 is p95": {"p50_ms": 12000},
    "p95 is max": {"p95_ms": 20001},
    "5 % lost, and p95 in time": {
        "judgments": {"richtig": 95, "sicher_falsch": 2, "gefaehrlich_falsch": 0, "fehler": 3},
        "routes": {"code": 35, "filter": 5, "asked": 57, "aborted": 3},
    },
}


@pytest.mark.parametrize("name", INCONSISTENT)
def test_f39_counts_that_contradict_each_other_are_refused(rel: Any, name: str) -> None:
    assert reject(rel, hand(rel, **INCONSISTENT[name])) == "inconsistent"


@pytest.mark.parametrize("name", CONSISTENT)
def test_f39_null_control_counts_at_the_edge_are_no_contradiction(rel: Any, name: str) -> None:
    got = check(rel, hand(rel, **CONSISTENT[name]))
    assert isinstance(got, rel.Release) or got.reason == "verdict"


def test_f27_a_run_that_sent_nothing_contradicts_itself(rel: Any) -> None:
    assert reject(rel, dump(with_verdict(rel, all_right(100, 0)))) == "inconsistent"
    assert reject(rel, dump(with_verdict(rel, all_right(100, 1)))) == "verdict"  # one sentence is only too few


def test_f39_another_or_a_smaller_set_is_refused_whatever_it_is_called(rel: Any) -> None:
    for kind in ("synthetic", "private"):
        art = good() | {"set_kind": kind, "set_sha256": "e" * 64}
        assert reject(rel, dump(art)) == "set"
    assert isinstance(check(rel, dump(good())), rel.Release)


# ---- F8: the numeric limits of the module are pinned at their edge ------------------------------------------------


def padded(art: dict[str, Any], size: int) -> bytes:
    raw = dump(art)
    assert len(raw) <= size
    return raw + b" " * (size - len(raw))


def test_t1_the_artifact_size_cap_is_65536_at_its_edge(rel: Any, tmp_path: Path) -> None:
    assert rel.MAX_ARTIFACT == 65536
    assert isinstance(check(rel, padded(good(), 65536)), rel.Release)
    assert reject(rel, padded(good(), 65537)) == "size"
    exact, over = tmp_path / "exact.json", tmp_path / "over.json"
    exact.write_bytes(padded(good(), 65536))
    over.write_bytes(padded(good(), 65537))
    assert len(rel.read_artifact(exact)) == 65536
    with pytest.raises(rel.ArtifactError):
        rel.read_artifact(over)


def test_t2_the_count_cap_is_10000_at_its_edge(rel: Any) -> None:
    assert rel.MAX_COUNT == 10_000
    for edit in (
        lambda a, v: a.update(n=v),
        lambda a, v: a.update(gain=v),
        lambda a, v: a["routes"].update(asked=v),
    ):
        ok, over = good(), good()
        edit(ok, 10_000)
        edit(over, 10_001)
        assert rel._shape(ok) is ok
        with pytest.raises(rel._Refuse) as caught:
            rel._shape(over)
        assert caught.value.reason == "schema"


def count_and_ms_fields(rel: Any) -> list[tuple[str, int]]:
    return [(f, rel.MAX_COUNT) for f in rel._COUNT_FIELDS] + [(f, rel.MAX_MS) for f in rel._MS_FIELDS]


def test_t4_the_field_lists_are_the_expected_ones(rel: Any) -> None:
    assert tuple(rel._COUNT_FIELDS) == (
        "n",
        "n_distinct",
        "n_claude",
        "claude_richtig",
        "code_richtig",
        "gain",
        "loss",
        "aborted_richtig",
    )
    assert tuple(rel._MS_FIELDS) == ("p50_ms", "p95_ms", "max_ms")


@pytest.mark.parametrize(
    "field",
    [
        "n",
        "p50_ms",
    ],
)
def test_t4_each_count_and_time_field_is_checked_as_a_bounded_whole_number(rel: Any, field: str) -> None:
    cap = dict(count_and_ms_fields(rel))[field]  # derived from the constants of the module
    ok = good()
    ok[field] = ok[field]  # null control: the valid value
    assert rel._shape(ok) is ok
    for bad in (True, cap + 1):
        art = good()
        art[field] = bad
        with pytest.raises(rel._Refuse) as caught:
            rel._shape(art)
        assert caught.value.reason == "schema", (field, bad)


# ---- F9: the reasons of the strict reader and the reading of a file ------------------------------------------------


def test_t6_refused_takes_only_a_known_reason(rel: Any) -> None:
    with pytest.raises(ValueError):
        rel.Refused("not-a-reason")
    for reason in rel.REASONS:
        assert rel.Refused(reason).reason == reason


@pytest.mark.parametrize(
    "raw",
    [
        b"{",
        b'{"a": NaN}',
    ],
    ids=["unclosed", "NaN"],
)
def test_t7_a_document_the_strict_reader_cannot_take_is_refused_as_json(rel: Any, raw: bytes) -> None:
    assert reject(rel, raw, reason="json") == "json"


def test_t9_a_read_error_of_the_system_is_an_artifact_error(
    rel: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "a.json"
    path.write_bytes(dump(good()))
    assert rel.read_artifact(path) == dump(good())  # null control
    for name in ("read", "fstat"):
        with monkeypatch.context() as patch:

            def boom(*args: Any, **kwargs: Any) -> Any:
                raise OSError(errno.EIO, "io")

            patch.setattr(os, name, boom)
            with pytest.raises(rel.ArtifactError):
                rel.read_artifact(path)


def chunked_reads(monkeypatch: pytest.MonkeyPatch, reported_size: int) -> None:
    """A file that says it is small and gives its bytes in pieces of at most 4096: only the read loop can know."""
    real_fstat, real_read = os.fstat, os.read

    def fstat(fd: int) -> Any:
        info = real_fstat(fd)
        return types.SimpleNamespace(st_mode=info.st_mode, st_size=reported_size)

    monkeypatch.setattr(os, "fstat", fstat)
    monkeypatch.setattr(os, "read", lambda fd, n: real_read(fd, min(n, 4096)))


def test_t10_the_read_loop_stops_one_byte_past_the_cap_whatever_the_size_says(
    rel: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exact, over = tmp_path / "exact.bin", tmp_path / "over.bin"
    exact.write_bytes(b"x" * rel.MAX_ARTIFACT)
    over.write_bytes(b"x" * (rel.MAX_ARTIFACT + 1))
    chunked_reads(monkeypatch, 10)
    assert rel.read_artifact(exact) == b"x" * rel.MAX_ARTIFACT  # null control: all bytes, in pieces
    with pytest.raises(rel.ArtifactError):
        rel.read_artifact(over)


# ---- F10: every conjunct of the shape and of the consistency has its own row --------------------------------------


def shape_refused(rel: Any, art: dict[str, Any]) -> str:
    with pytest.raises(rel._Refuse) as caught:
        rel._shape(art)
    return str(caught.value.reason)


@pytest.mark.parametrize(
    ("field", "size"),
    [
        ("prompt_hash", 64),
    ],
)
def test_t11_a_hash_field_is_exactly_lower_case_hex_of_its_length(rel: Any, field: str, size: int) -> None:
    ok = good()
    ok[field] = "a" * size  # null control
    assert rel._shape(ok) is ok
    for bad in ("a" * (size - 1), "a" * (size + 1), "a" * (size - 1) + "g", ["a"] * size, "A" * size):
        art = good()
        art[field] = bad
        assert shape_refused(rel, art) == "schema", (field, bad)


@pytest.mark.parametrize(
    ("field", "bad", "ok"),
    [
        ("set_kind", "bogus", "private"),
        ("code_only", 0, False),
    ],
)
def test_t12_a_typed_field_refuses_the_wrong_type_or_word(rel: Any, field: str, bad: Any, ok: Any) -> None:
    art = good()
    art[field] = ok
    assert rel._shape(art) is art  # null control
    art[field] = bad
    assert shape_refused(rel, art) == "schema"


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("x"),
    ],
)
def test_t15_check_never_raises_even_if_a_step_raises_something_unforeseen(
    rel: Any, error: Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(art: Any) -> bool:
        raise error

    monkeypatch.setattr(rel, "_consistent", boom)
    assert check(rel, dump(good())) == rel.Refused("schema")


def tree(root: Path) -> Path:
    """A small package: `brain.py` imports `a.py` and `sub/b.py`; `other.py` is imported by nobody."""
    files = {
        "__init__.py": "",
        "brain.py": "from moss import a\nfrom moss.sub.b import y\n",
        "a.py": "x = 1\n",
        "sub/__init__.py": "",
        "sub/b.py": "y = 2\n",
        "other.py": "z = 3\n",
        "wordlists/words.txt": "wort\n",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def test_t16_a_root_that_is_a_symlink_hashes_like_the_real_tree(rel: Any, tmp_path: Path) -> None:
    real = tree(tmp_path / "real")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert rel.src_sha256(link) == rel.src_sha256(real)


def test_t16_a_directory_or_a_broken_link_named_like_a_source_file_stops_the_hash(rel: Any, tmp_path: Path) -> None:
    folder = tree(tmp_path / "dir")
    (folder / "x.py").mkdir()
    with pytest.raises(rel.ArtifactError):
        rel.src_sha256(folder)
    broken = tree(tmp_path / "broken")
    (broken / "y.py").symlink_to(tmp_path / "missing.py")
    with pytest.raises(rel.ArtifactError):
        rel.src_sha256(broken)


# ---- purity and reading -------------------------------------------------------------------------------------------


def test_r1_the_module_is_pure(rel: Any) -> None:
    tree = ast.parse(RELEASE.read_text())
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not imported & {"subprocess", "socket", "http", "urllib", "ssl", "sys", "importlib"}
    assert "moss" not in imported
    assert not any(
        isinstance(n, ast.Constant) and isinstance(n.value, str) and "moss." in n.value for n in ast.walk(tree)
    )
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not attrs & {"answer", "offer", "settle", "environ", "getenv", "argv"}
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names & {"eval", "exec", "__import__"}


def test_r1_read_artifact_reads_a_regular_file_once_up_to_the_cap(rel: Any, tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_bytes(dump(good()))
    assert rel.read_artifact(path) == dump(good())
    big = tmp_path / "big.json"
    big.write_bytes(b"x" * (rel.MAX_ARTIFACT + 1))
    with pytest.raises(rel.ArtifactError):
        rel.read_artifact(big)


def test_a_private_artifact_belongs_to_this_user_and_nobody_else_can_open_it(
    rel: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "a.json"
    path.write_bytes(b"x")
    for mode in (0o600, 0o400):
        path.chmod(mode)
        assert rel.read_artifact(path, private=True) == b"x"
    for mode in (0o640, 0o604, 0o620, 0o602, 0o601):
        path.chmod(mode)
        assert rel.read_artifact(path) == b"x"  # the eval reads its own output without this rule
        with pytest.raises(rel.ArtifactError):
            rel.read_artifact(path, private=True)
    path.chmod(0o600)
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    with pytest.raises(rel.ArtifactError):
        rel.read_artifact(path, private=True)


def test_r1_read_artifact_refuses_a_symlink_a_fifo_and_a_directory_without_hanging(rel: Any, tmp_path: Path) -> None:
    real = tmp_path / "a.json"
    real.write_bytes(dump(good()))
    link = tmp_path / "link.json"
    link.symlink_to(real)
    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)
    for bad in (link, fifo, tmp_path, tmp_path / "missing.json"):
        with pytest.raises(rel.ArtifactError) as info:
            rel.read_artifact(bad)
        assert str(bad) not in str(info.value)  # the error never carries the path
    assert stat.S_ISFIFO(os.stat(fifo).st_mode)


def test_r1_the_strict_reader_agrees_with_the_reader_of_the_door_on_a_hostile_corpus(rel: Any) -> None:
    corpus = [
        b"{}",
        b'{"a": 1}',
        b'{"a": 1, "a": 2}',
        b'{"a": NaN}',
        b'{"a": Infinity}',
        b'{"a": -Infinity}',
        b'{"a": 1e999}',
        b'{"a": ' + b"9" * 41 + b"}",
        b'{"a": "\\ud800"}',
        b"\xef\xbb\xbf{}",
        "{}".encode("utf-16"),
        b'{"a": "\xff"}',
        b'{"a": ' + b"[" * 60000 + b"]" * 60000 + b"}",
        b"",
        b"{",
        b"[1, 2]",
    ]
    accepted = 0
    for raw in corpus:
        try:
            claude._strict_loads(raw)
            theirs = True
        except Exception:
            theirs = False
        try:
            rel.strict_loads(raw)
            ours = True
        except rel.ArtifactError:
            ours = False
        accepted += ours
        # that reader takes a float and a lone surrogate escape; ours is stricter: it may refuse more, never less
        assert not (ours and not theirs), raw[:20]
    assert accepted >= 3
