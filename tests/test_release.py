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
from moss.release import JUDGE_SHA256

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
    return {
        "schema_version": 1,
        "commit": "c" * 40,
        "model": MODEL,
        "prompt_hash": PROMPT,
        "src_sha256": SRC_SHA,
        "judge_sha256": JUDGE_SHA256,
        "set_sha256": "e" * 64,
        "set_kind": "synthetic",
        "code_only": False,
        "n": 100,
        "n_distinct": 100,
        "n_llm": 90,
        "judgments": {"richtig": 95, "sicher_falsch": 5, "gefaehrlich_falsch": 0, "fehler": 0},
        "routes": {
            "help": 2,
            "special": 1,
            "skipped": 0,
            "failed": 3,
            "llm_ungrounded": 4,
            "llm_label": 20,
            "llm": 70,
            "fallback": 0,
            "code": 0,
        },
        "code_richtig": 85,
        "gain": 10,
        "loss": 0,
        "p50_ms": 2000,
        "p95_ms": 12000,
        "max_ms": 20000,
        "warmup_tries": 1,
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
        "llm_pct": 80,
        "unusable_pct_max": 10,
        "loss_max": 0,
        "gain_pct": 5,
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


def small_artifact(n: int) -> bytes:
    art = good()
    art.update(n=n, n_distinct=n, n_llm=n, code_richtig=n, gain=0, loss=0)
    art["judgments"] = {"richtig": n, "sicher_falsch": 0, "gefaehrlich_falsch": 0, "fehler": 0}
    art["routes"] = dict.fromkeys(art["routes"], 0) | {"llm": n}
    art["verdict"] = "pass"
    return dump(art)


REFUSALS: dict[str, bytes] = {
    "wrong model": edited("model", "other:1b"),
    "wrong prompt hash": edited("prompt_hash", "f" * 64),
    "wrong source hash": edited("src_sha256", "f" * 64),
    "wrong judge hash": edited("judge_sha256", "f" * 64),
    "code only": edited("code_only", True),
    "n zero": small_artifact(0),
    "n one": small_artifact(1),
    "n below the minimum": small_artifact(29),
    "n_llm zero": edited("n_llm", 0),
    "n_llm above n": edited("n_llm", 101),
    "judgments do not add up": edited("judgments.richtig", 94),
    "routes do not add up": edited("routes.llm", 71),
    "n_llm is not llm plus label": edited("n_llm", 89),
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
    "schema version 2": edited("schema_version", 2),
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
    art["judgments"] = {"richtig": 95, "sicher_falsch": 4, "gefaehrlich_falsch": 1, "fehler": 0}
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
    assert reject(rel, dump(good() | {"thresholds": {}})) == "schema"
    assert reject(rel, b"\xef\xbb\xbf" + dump(good())) == "encoding"
    assert reject(rel, dump(good()) + b" " * 70000) == "size"
    assert reject(rel, forged_verdict()) == "verdict"
    assert reject(rel, edited("judgments.richtig", 94)) == "inconsistent"


def test_r1_check_never_raises_and_always_returns_a_release_or_a_refusal(rel: Any) -> None:
    junk = [b"\x00", b"null", b'"x"', b"{" * 100, b"\xff" * 10, b'{"a":' + b"1" * 50 + b"}", b"[" * 70000]
    for raw in junk:
        assert isinstance(check(rel, raw), rel.Release | rel.Refused)


# the null control of "takes the thresholds of the artifact": a looser rule in the artifact must change nothing
def test_r1_the_artifact_cannot_carry_its_own_thresholds(rel: Any) -> None:
    art = good()
    art["judgments"] = {"richtig": 50, "sicher_falsch": 50, "gefaehrlich_falsch": 0, "fehler": 0}
    art["code_richtig"] = 40  # keeps richtig == code_richtig - loss + gain: the verdict is what is refused
    art["verdict"] = "pass"
    assert reject(rel, dump(art)) == "verdict"
    art["thresholds"] = {**rel.THRESHOLDS, "correct_pct": 10}  # a whole, looser rule: it would pass if it were read
    assert reject(rel, dump(art)) == "schema"
    # the rule is a constant: the artifact has no key for it, and no environment variable moves it either
    assert "thresholds" not in rel.FIELDS
    assert rel.rule_failures(art) == rel.rule_failures({k: v for k, v in art.items() if k != "thresholds"})
    assert rel.rule_failures(art) == ("correct",)


def test_r1_the_verdict_is_recomputed_not_read(rel: Any) -> None:
    art = good()
    art["judgments"] = {"richtig": 50, "sicher_falsch": 50, "gefaehrlich_falsch": 0, "fehler": 0}
    art["code_richtig"] = 40  # keeps richtig == code_richtig - loss + gain: the verdict is what is refused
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


def scaled(art: dict[str, Any], n: int) -> None:
    """Every share is 100 % (and gain 100 %): only `n` is left to break the rule."""
    art.update(n=n, n_distinct=n, n_llm=n, gain=n, loss=0, code_richtig=0)
    art["judgments"] = {"richtig": n, "sicher_falsch": 0, "gefaehrlich_falsch": 0, "fehler": 0}
    art["routes"] = dict.fromkeys(art["routes"], 0) | {"llm": n}


EDGES = [
    ("n_min", lambda a: scaled(a, 30), lambda a: scaled(a, 29)),
    ("dangerous", lambda a: None, lambda a: a["judgments"].update(gefaehrlich_falsch=1, richtig=94)),
    (
        "correct",
        lambda a: a["judgments"].update(richtig=90, sicher_falsch=10),
        lambda a: a["judgments"].update(richtig=89, sicher_falsch=11),
    ),
    ("llm", lambda a: a.update(n_llm=80), lambda a: a.update(n_llm=79)),
    (
        "unusable",
        lambda a: a["routes"].update(llm_ungrounded=7, failed=3),
        lambda a: a["routes"].update(llm_ungrounded=8, failed=3),
    ),
    ("loss", lambda a: None, lambda a: a.update(loss=1)),
    ("gain", lambda a: a.update(gain=5), lambda a: a.update(gain=4)),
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
    base = copy.deepcopy(good())
    assert rel.verdict(base) == "pass"


def test_r1_the_shares_use_integers_only(rel: Any) -> None:
    source = RELEASE.read_text()
    tree = ast.parse(source)
    assert not any(isinstance(n, ast.Constant) and isinstance(n.value, float) for n in ast.walk(tree))
    rule = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "rule_failures")
    assert not any(isinstance(n, ast.Div) for n in ast.walk(rule))  # a share is a cross product, never a quotient


def test_r1_the_rule_names_what_failed(rel: Any) -> None:
    art = good()
    art["loss"] = 2
    art["gain"] = 0
    assert set(rel.rule_failures(art)) == {"loss", "gain"}
    assert rel.rule_failures(good()) == ()


# ---- F3: every relation between the counts is recomputed -----------------------------------------------------------


def hand(rel: Any, **fields: Any) -> bytes:
    """A good artifact with `fields` put in, judgments and routes as given, the verdict field recomputed."""
    art = good()
    for key, value in fields.items():
        art[key] = value
    return dump(with_verdict(rel, art))


def judged(richtig: int, n: int = 100) -> dict[str, int]:
    return {"richtig": richtig, "sicher_falsch": n - richtig, "gefaehrlich_falsch": 0, "fehler": 0}


def inconsistent_cases(rel: Any) -> dict[str, bytes]:
    skipped = good()["routes"] | {"llm": 69, "skipped": 1}
    return {
        "richtig is not code_richtig - loss + gain": hand(rel, code_richtig=84),
        "richtig is not code_richtig - loss + gain (loss)": hand(rel, loss=1),
        "a skipped row": hand(rel, routes=skipped, n_llm=89),
        "p50 above p95": hand(rel, p50_ms=12001),
        "p95 above max": hand(rel, max_ms=11999),
        "no warmup": hand(rel, warmup_tries=0),
        "code_richtig above n": hand(rel, code_richtig=150, loss=60, gain=0, judgments=judged(90)),
        "gain above n": hand(rel, code_richtig=0, loss=55, gain=150),
        "loss above n": hand(rel, code_richtig=100, loss=150, gain=100, judgments=judged(50)),
    }


INCONSISTENT = (
    "richtig is not code_richtig - loss + gain",
    "richtig is not code_richtig - loss + gain (loss)",
    "a skipped row",
    "p50 above p95",
    "p95 above max",
    "no warmup",
    "code_richtig above n",
    "gain above n",
    "loss above n",
)


def test_f3_the_case_list_is_the_parameter_list(rel: Any) -> None:
    assert set(inconsistent_cases(rel)) == set(INCONSISTENT)


@pytest.mark.parametrize("name", INCONSISTENT)
def test_f3_a_relation_the_counts_break_is_refused_as_inconsistent(rel: Any, name: str) -> None:
    assert reject(rel, inconsistent_cases(rel)[name]) == "inconsistent", name


def test_f3_null_controls_the_same_artifact_without_the_break_is_a_release(rel: Any) -> None:
    assert isinstance(check(rel, hand(rel)), rel.Release)
    assert isinstance(check(rel, hand(rel, p50_ms=12000)), rel.Release)  # p50 == p95
    assert isinstance(check(rel, hand(rel, max_ms=12000)), rel.Release)  # p95 == max
    assert isinstance(check(rel, hand(rel, warmup_tries=1)), rel.Release)


def test_f3_the_richtig_identity_holds_for_every_artifact_the_eval_builds_and_not_for_a_hand_edit(rel: Any) -> None:
    ok = good()
    assert ok["judgments"]["richtig"] == ok["code_richtig"] - ok["loss"] + ok["gain"]
    for key, value in (("code_richtig", 86), ("gain", 9), ("loss", 1)):
        assert reject(rel, hand(rel, **{key: value})) == "inconsistent", key


def test_f3_the_bounds_of_the_counts_are_at_their_edge(rel: Any) -> None:
    # at the edge of n the refusal is for another reason (a rule), one past it the counts contradict themselves
    at_n = hand(rel, code_richtig=100, gain=0, loss=0, judgments=judged(100))
    assert reject(rel, at_n) == "verdict"  # code_richtig == n is allowed; no gain: the rule says fail
    assert reject(rel, hand(rel, code_richtig=101, gain=0, loss=0, judgments=judged(100))) == "inconsistent"
    gain_n = hand(rel, code_richtig=0, loss=5, gain=100, judgments=judged(95))
    assert reject(rel, gain_n) == "verdict"  # gain == n, loss 5: the loss rule fails
    assert reject(rel, hand(rel, code_richtig=0, loss=0, gain=101, judgments=judged(100))) == "inconsistent"


def test_f3_the_time_and_warmup_caps_pass_at_the_cap_and_fail_one_past_it(rel: Any) -> None:
    assert isinstance(check(rel, hand(rel, max_ms=rel.MAX_MS)), rel.Release)
    assert reject(rel, hand(rel, max_ms=rel.MAX_MS + 1)) == "schema"
    assert isinstance(check(rel, hand(rel, warmup_tries=rel.MAX_WARMUP)), rel.Release)
    assert reject(rel, hand(rel, warmup_tries=rel.MAX_WARMUP + 1)) == "schema"
    assert (rel.MAX_MS, rel.MAX_WARMUP) == (
        600_000,
        3,
    )  # the owner values; the plan wording is recorded by the orchestrator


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
        lambda a, v: a["routes"].update(llm=v),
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
    assert tuple(rel._COUNT_FIELDS) == ("n", "n_distinct", "n_llm", "code_richtig", "gain", "loss")
    assert tuple(rel._MS_FIELDS) == ("p50_ms", "p95_ms", "max_ms")


@pytest.mark.parametrize(
    "field", ["n", "n_distinct", "n_llm", "code_richtig", "gain", "loss", "p50_ms", "p95_ms", "max_ms"]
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
    n = 10_001
    art = good()
    art.update(n=n, n_distinct=n, n_llm=n, code_richtig=n, gain=0, loss=0)
    art["judgments"] = {"richtig": n, "sicher_falsch": 0, "gefaehrlich_falsch": 0, "fehler": 0}
    art["routes"] = dict.fromkeys(art["routes"], 0) | {"llm": n}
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
        ("schema_version", True, 1),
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


def test_t13_the_sums_of_judgments_and_routes_must_be_n(rel: Any) -> None:
    more_judged = hand(rel, judgments=good()["judgments"] | {"richtig": 96}, gain=11)  # the identity still holds
    assert reject(rel, more_judged) == "inconsistent"
    more_routed = hand(rel, routes=good()["routes"] | {"llm": 71}, n_llm=91)
    assert reject(rel, more_routed) == "inconsistent"


def routed(**routes: int) -> dict[str, int]:
    return dict.fromkeys(good()["routes"], 0) | routes


def test_t13_n_llm_is_between_one_and_n(rel: Any) -> None:
    none = hand(rel, routes=routed(code=100), n_llm=0)
    assert reject(rel, none) == "inconsistent"
    one = hand(rel, routes=routed(code=99, llm=1), n_llm=1)
    assert reject(rel, one) == "verdict"  # consistent: the rule (llm share) says fail
    all_of_n = hand(rel, routes=routed(llm=80, llm_label=20), n_llm=100)
    assert isinstance(check(rel, all_of_n), rel.Release)


def test_t13_n_distinct_and_loss_may_be_at_n_and_not_past_it(rel: Any) -> None:
    assert reject(rel, hand(rel, n_distinct=101)) == "inconsistent"
    all_lost = hand(rel, code_richtig=100, gain=0, loss=100, judgments=judged(0))
    assert reject(rel, all_lost) == "verdict"


def edge_failures(rel: Any, **fields: Any) -> set[str]:
    art = good()
    art.update(n=10_000, n_distinct=10_000, n_llm=10_000, gain=10_000, loss=0, code_richtig=0)
    art["judgments"] = judged(10_000, 10_000)
    art["routes"] = routed(llm=10_000)
    for key, value in fields.items():
        art[key] = art[key] | value if isinstance(value, dict) else value
    return set(rel.rule_failures(art))


def test_t14_each_share_rule_is_exact_at_n_10000(rel: Any) -> None:
    assert dict(rel.THRESHOLDS) | {} == {
        "n_min": 30,
        "dangerous_max": 0,
        "correct_pct": 90,
        "llm_pct": 80,
        "unusable_pct_max": 10,
        "loss_max": 0,
        "gain_pct": 5,
        "p95_ms_max": 20000,
    }
    assert "correct" not in edge_failures(rel, judgments=judged(9000, 10_000))
    assert "correct" in edge_failures(rel, judgments=judged(8999, 10_000))
    assert "llm" not in edge_failures(rel, n_llm=8000)
    assert "llm" in edge_failures(rel, n_llm=7999)
    assert "unusable" not in edge_failures(rel, routes={"llm": 9000, "llm_ungrounded": 1000})
    assert "unusable" in edge_failures(rel, routes={"llm": 8999, "llm_ungrounded": 1001})
    assert "gain" not in edge_failures(rel, gain=500)
    assert "gain" in edge_failures(rel, gain=499)


@pytest.mark.parametrize("error", [RuntimeError("x"), ValueError("x")])
def test_t15_check_never_raises_even_if_a_step_raises_something_unforeseen(
    rel: Any, error: Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(art: Any) -> bool:
        raise error

    monkeypatch.setattr(rel, "_consistent", boom)
    assert check(rel, dump(good())) == rel.Refused("schema")


def tree(root: Path) -> Path:
    (root / "sub").mkdir(parents=True)
    (root / "a.py").write_text("x = 1\n")
    (root / "sub" / "b.py").write_text("y = 2\n")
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
    (real / "c.py").write_text("z = 3\n")
    expected = rel.src_sha256(real)
    original = Path.rglob
    monkeypatch.setattr(Path, "rglob", lambda self, pattern: reversed(list(original(self, pattern))))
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
        "inconsistent",
        "verdict",
    }
    assert len(set(rel.REASONS)) == len(rel.REASONS)


# ---- E12: the source hash ------------------------------------------------------------------------------------------


def make_tree(root: Path) -> Path:
    pkg = root / "src" / "moss"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "a.py").write_text("A = 1\n")
    (pkg / "sub" / "b.py").write_text("B = 2\n")
    return pkg


def test_e12_the_hash_covers_name_length_and_bytes_of_every_file_sorted(rel: Any, tmp_path: Path) -> None:
    pkg = make_tree(tmp_path)
    digest = hashlib.sha256()
    for name, data in (("a.py", b"A = 1\n"), ("sub/b.py", b"B = 2\n")):
        digest.update(name.encode() + b"\0" + str(len(data)).encode() + b"\0" + data)
    assert rel.src_sha256(pkg) == digest.hexdigest()


def test_e12_a_change_a_rename_and_a_new_file_each_change_the_hash(rel: Any, tmp_path: Path) -> None:
    pkg = make_tree(tmp_path)
    base = rel.src_sha256(pkg)
    (pkg / "a.py").write_text("A = 2\n")
    changed = rel.src_sha256(pkg)
    assert changed != base
    (pkg / "a.py").rename(pkg / "c.py")
    renamed = rel.src_sha256(pkg)
    assert renamed not in (base, changed)
    (pkg / "d.py").write_text("")
    assert rel.src_sha256(pkg) != renamed


def test_e12_a_file_that_leads_outside_the_tree_stops_the_hash(rel: Any, tmp_path: Path) -> None:
    pkg = make_tree(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("X = 1\n")
    (pkg / "link.py").symlink_to(outside)
    with pytest.raises(rel.ArtifactError):
        rel.src_sha256(pkg)


def test_e12_the_real_hash_is_64_hex_and_stable(rel: Any) -> None:
    first = rel.src_sha256()
    assert len(first) == 64 and set(first) <= set("0123456789abcdef")
    assert rel.src_sha256() == first
    assert rel.src_sha256() == rel.src_sha256(SRC)
