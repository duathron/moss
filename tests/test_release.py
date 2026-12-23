"""Part 1e-1, rows R1 and E12: `moss.release` checks an eval artifact; it never trusts a number the artifact brings.

The module is pure: no other module of moss, no `subprocess`, no network, no environment. Every refusal is a fixed word.
"""

import ast
import copy
import errno
import hashlib
import json
import os
import stat
import types
from pathlib import Path
from typing import Any

import pytest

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


def test_r1_a_private_set_kind_is_allowed_too(rel: Any) -> None:
    art = good()
    art["set_kind"] = "private"
    assert isinstance(check(rel, dump(art)), rel.Release)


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


def dropped(path: str) -> bytes:
    art = good()
    target: Any = art
    *head, last = path.split(".")
    for part in head:
        target = target[part]
    del target[last]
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
    "n zero": dump(all_right(0, 0)),
    "one sentence": dump(all_right(1, 1)),
    "too few sentences sent": dump(all_right(100, 29)),
    "nothing sent": dump(all_right(100, 0)),
    "a sentence twice": edited("n_distinct", 99),
    "judgments do not add up": edited("judgments.richtig", 94),
    "routes do not add up": edited("routes.asked", 59),
    "n_claude is not asked plus aborted": edited("n_claude", 59),
    "n_distinct above n": edited("n_distinct", 101),
    "bool as a number": edited("n", True),
    "float as a number": edited("n", 100.0),
    "float with an exponent": b'{"x": 1e999}',
    "negative zero": dump(good()).replace(b'"loss": 0', b'"loss": -0'),
    "number too large": edited("n", 10001),
    "negative number": edited("loss", -1),
    "a string as a number": edited("n", "100"),
    "field thresholds": dump(good() | {"thresholds": {"n_min": 1}}),
    "missing field": dropped("gain"),
    "extra field in routes": edited("routes.extra", 0),
    "set kind not allowed": edited("set_kind", "claude"),
    "model name as a number": edited("model", 5),
    "hash with capitals": edited("prompt_hash", "A" * 64),
    "hash too short": edited("src_sha256", "b" * 63),
    "commit not hex": edited("commit", "zz"),
    "schema version 1": edited("schema_version", 1),
    "verdict not a word": edited("verdict", "maybe"),
    "root is a list": b"[]",
    "root is a number": b"5",
    "empty": b"",
    "not json": b"{",
    "BOM": b"\xef\xbb\xbf" + dump(good()),
    "UTF-16": dump(good()).decode().encode("utf-16"),
    "invalid UTF-8": b'{"model": "\xff"}',
    "60000 levels": b'{"a": ' + b"[" * 60000 + b"]" * 60000 + b"}",
    "lone surrogate": dump(good()).replace(b'"synthetic"', b'"\\ud800"'),
    "duplicate key": dump(good())[:-1] + b', "n": 100}',
    "key with a capital": dump(good()).replace(b'"n":', b'"N":'),
    "NaN": dump(good()).replace(b"100", b"NaN", 1),
    "Infinity": dump(good()).replace(b"100", b"Infinity", 1),
    "too big": dump(good()) + b" " * 70000,
    "compare.json": dump({"local": {"n": 30}, "haiku": {"n": 30}, "sonnet": {"n": 30}, "code": {"n": 30}}),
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


def test_r1_a_refusal_for_each_named_reason_class(rel: Any) -> None:
    assert reject(rel, edited("model", "other:1b")) == "model"
    assert reject(rel, edited("prompt_hash", "f" * 64)) == "prompt"
    assert reject(rel, edited("src_sha256", "f" * 64)) == "source"
    assert reject(rel, edited("judge_sha256", "f" * 64)) == "judge"
    assert reject(rel, edited("set_sha256", "f" * 64)) == "set"
    assert reject(rel, dump(good() | {"thresholds": {}})) == "schema"
    assert reject(rel, b"\xef\xbb\xbf" + dump(good())) == "encoding"
    assert reject(rel, dump(good()) + b" " * 70000) == "size"
    assert reject(rel, forged_verdict()) == "verdict"
    assert reject(rel, edited("judgments.richtig", 94)) == "inconsistent"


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
    "the same with gain": {"gain": 11},
    "the same with loss": {"loss": 1},
    "the same with the right ones among the lost": {"aborted_richtig": 0},
    "judgments above n": {"judgments": {"richtig": 95, "sicher_falsch": 4, "gefaehrlich_falsch": 0, "fehler": 2}},
    "routes above n": {"routes": {"code": 36, "filter": 5, "asked": 58, "aborted": 2}},
    "more errors than lost answers": {
        "judgments": {"richtig": 95, "sicher_falsch": 2, "gefaehrlich_falsch": 0, "fehler": 3}
    },
    "a lost answer that is no error": {
        "judgments": {"richtig": 95, "sicher_falsch": 4, "gefaehrlich_falsch": 0, "fehler": 1}
    },
    "n_claude is not asked plus aborted": {"n_claude": 61},
    "lost answers left out of n_claude": {"n_claude": 58},
    "more right answers than answers": {"claude_richtig": 59},
    "more right answers than right sentences": {
        "judgments": {"richtig": 56, "sicher_falsch": 42, "gefaehrlich_falsch": 0, "fehler": 2},
        "code_richtig": 45,
    },
    "more right sentences of the code than it read": {"claude_richtig": 54},
    "more right ones among the lost than lost ones": {"aborted_richtig": 3, "code_richtig": 86},
    "more gain than right answers": {"gain": 58, "code_richtig": 38},
    "more loss than wrong answers": {"loss": 2, "code_richtig": 86},
    "n_distinct above n": {"n_distinct": 101},
    "p50 above p95": {"p50_ms": 12001},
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
    "every answer right": {"claude_richtig": 58},
    "the code right on all it read": {"claude_richtig": 55},
    "as many right among the lost as lost ones": {"aborted_richtig": 2, "code_richtig": 85},
    "gain on every right answer": {"gain": 57, "code_richtig": 39},
    "loss on every wrong answer": {"loss": 1, "code_richtig": 85},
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


def test_f39_the_constant_is_the_hash_of_the_shipped_set(rel: Any) -> None:
    data = (SRC.parent.parent / "evals" / "synthetic.jsonl").read_bytes()
    assert hashlib.sha256(data).hexdigest() == rel.SET_SHA256


def test_f3_the_cap_of_a_duration_passes_at_the_cap_and_fails_one_past_it(rel: Any) -> None:
    assert isinstance(check(rel, hand(rel, max_ms=rel.MAX_MS)), rel.Release)
    assert reject(rel, hand(rel, max_ms=rel.MAX_MS + 1)) == "schema"
    assert rel.MAX_MS == 600_000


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


def test_t3_a_number_has_at_most_nine_digits(rel: Any) -> None:
    assert rel.MAX_JSON_DIGITS == 9
    assert rel.strict_loads(b"123456789") == 123456789
    with pytest.raises(rel.ArtifactError):
        rel.strict_loads(b"1234567890")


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
        "n_distinct",
        "n_claude",
        "claude_richtig",
        "code_richtig",
        "gain",
        "loss",
        "aborted_richtig",
        "p50_ms",
        "p95_ms",
        "max_ms",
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


def test_t4_a_count_over_the_cap_with_consistent_parts_is_refused_as_schema(rel: Any) -> None:
    art = all_right(10_001, 10_001)
    assert reject(rel, dump(with_verdict(rel, art))) == "schema"


def test_t5_the_set_kind_other_is_a_known_kind_the_rule_refuses(rel: Any) -> None:
    art = good()
    art["set_kind"] = "other"
    assert "set_kind" in rel.rule_failures(art)
    assert reject(rel, dump(with_verdict(rel, art))) == "verdict"
    assert isinstance(check(rel, dump(good())), rel.Release)  # null control: "synthetic"


def test_t6_refused_takes_only_a_known_reason(rel: Any) -> None:
    with pytest.raises(ValueError):
        rel.Refused("not-a-reason")
    for reason in rel.REASONS:
        assert rel.Refused(reason).reason == reason


# ---- F9: the reasons of the strict reader and the reading of a file ------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        b"{",
        b'{"a": 1, "a": 2}',
        b'{"a": 1.5}',
        b'{"a": NaN}',
    ],
    ids=["unclosed", "duplicate key", "float", "NaN"],
)
def test_t7_a_document_the_strict_reader_cannot_take_is_refused_as_json(rel: Any, raw: bytes) -> None:
    assert reject(rel, raw, reason="json") == "json"


def test_t8_invalid_utf8_without_a_bom_is_refused_as_encoding(rel: Any) -> None:
    assert reject(rel, b"\xff\xfe{}", reason="encoding") == "encoding"
    assert reject(rel, b"\xef\xbb\xbf{}", reason="encoding") == "encoding"  # the BOM itself, as before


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
    [("prompt_hash", 64), ("src_sha256", 64), ("judge_sha256", 64), ("set_sha256", 64), ("commit", 40)],
)
def test_t11_a_hash_field_is_exactly_lower_case_hex_of_its_length(rel: Any, field: str, size: int) -> None:
    ok = good()
    ok[field] = "a" * size  # null control
    assert rel._shape(ok) is ok
    for bad in ("a" * (size - 1), "a" * (size + 1), "a" * (size - 1) + "g", ["a"] * size, "A" * size):
        art = good()
        art[field] = bad
        assert shape_refused(rel, art) == "schema", (field, bad)


def test_t11_the_commit_may_also_be_the_word_unknown(rel: Any) -> None:
    art = good()
    art["commit"] = "unknown"
    assert rel._shape(art) is art


@pytest.mark.parametrize(
    ("field", "bad", "ok"),
    [
        ("schema_version", 2.0, 2),
        ("model", 5, "m"),
        ("set_kind", "bogus", "private"),
        ("code_only", 0, False),
        ("verdict", "maybe", "fail"),
    ],
)
def test_t12_a_typed_field_refuses_the_wrong_type_or_word(rel: Any, field: str, bad: Any, ok: Any) -> None:
    art = good()
    art[field] = ok
    assert rel._shape(art) is art  # null control
    art[field] = bad
    assert shape_refused(rel, art) == "schema"


def test_t12_a_closed_counts_object_refuses_an_extra_key_even_if_the_sum_holds(rel: Any) -> None:
    art = good()
    art["judgments"]["extra"] = 0
    assert shape_refused(rel, art) == "schema"


def test_t14_the_share_is_exact_at_n_10000_and_counts_only_what_was_sent(rel: Any) -> None:
    art = good()
    share(8100, 9000)(art)
    assert rel.rule_failures(art) == ()
    share(8099, 9000)(art)  # 90.99 % of all 10,000 sentences are right, but only 89.99 % of those that were sent
    assert rel.rule_failures(art) == ("correct",)


@pytest.mark.parametrize("error", [RuntimeError("x"), ValueError("x")])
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


def test_t16_a_module_loaded_through_a_symlinked_file_hashes_the_real_package(rel: Any, tmp_path: Path) -> None:
    import importlib.util
    import sys

    link = tmp_path / "release.py"
    link.symlink_to(Path(rel.__file__).resolve())
    spec = importlib.util.spec_from_file_location("release_via_link", link)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_via_link"] = module
    try:
        spec.loader.exec_module(module)
        assert module.src_sha256() == rel.src_sha256()
    finally:
        del sys.modules["release_via_link"]


def test_t16_the_order_of_the_directory_listing_does_not_change_the_hash(
    rel: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tree(tmp_path / "real")
    (real / "wordlists" / "more.txt").write_text("mehr\n")
    expected = rel.src_sha256(real)
    original = os.walk

    def backwards(top: Any, **kw: Any) -> Any:
        for folder, subfolders, files in original(top, **kw):
            subfolders.reverse()
            yield folder, subfolders, files[::-1]

    monkeypatch.setattr(os, "walk", backwards)
    assert rel.src_sha256(real) == expected


def test_t16_a_directory_or_a_broken_link_named_like_a_source_file_stops_the_hash(rel: Any, tmp_path: Path) -> None:
    folder = tree(tmp_path / "dir")
    (folder / "x.py").mkdir()
    with pytest.raises(rel.ArtifactError):
        rel.src_sha256(folder)
    broken = tree(tmp_path / "broken")
    (broken / "y.py").symlink_to(tmp_path / "missing.py")
    with pytest.raises(rel.ArtifactError):
        rel.src_sha256(broken)


def test_t17_the_recursion_arm_of_the_strict_reader(rel: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not reachable by a real document on this Python (the scanner takes 32000 levels at a recursion limit of 50),
    so the arm is pinned by injecting the error."""

    def deep(*args: Any, **kwargs: Any) -> Any:
        raise RecursionError

    monkeypatch.setattr(rel.json, "loads", deep)
    with pytest.raises(rel.ArtifactError):
        rel.strict_loads(b"[]")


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


def test_r1_a_number_with_ten_digits_is_refused_by_ours_and_taken_by_theirs(rel: Any) -> None:
    raw = b'{"a": 1234567890}'
    assert claude._strict_loads(raw) == {"a": 1234567890}
    with pytest.raises(rel.ArtifactError):
        rel.strict_loads(raw)


def test_r1_reasons_are_closed(rel: Any) -> None:
    assert set(rel.REASONS) == {
        "size",
        "encoding",
        "json",
        "schema",
        "model",
        "prompt",
        "source",
        "judge",
        "set",
        "inconsistent",
        "verdict",
    }
    assert len(set(rel.REASONS)) == len(rel.REASONS)
