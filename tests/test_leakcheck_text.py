"""Rows L1-L7: folding, terms, candidates, match, configuration. Synthetic terms and a test-only key."""

import hmac
import os
import stat
import subprocess
import types
from pathlib import Path

import pytest

from moss import leakcheck
from moss.leakcheck import (
    ConfigError,
    candidates,
    digest,
    fold,
    has_long_run,
    load_config,
    load_key,
    match,
    normalize_term,
)

KEY = bytes.fromhex("ab" * 32)
H64 = "0123456789abcdef" * 4


def hashes_for(*terms: str) -> frozenset[str]:
    return frozenset(digest(KEY, normalize_term(t)) for t in terms)


def hit(text: str, *terms: str) -> bool:
    return match(text, KEY, hashes_for(*terms))


def arabic(digits: str) -> str:
    return "".join(chr(0x660 + int(d)) for d in digits)


# ---- L1 / L2: normalize_term


@pytest.mark.parametrize(
    ("term", "expected"),
    [
        ("Erika Musterfrau", "erika musterfrau"),
        ("+49 151 000-0000", "1510000000"),
        ("0049 151 0000000", "1510000000"),
        ("0151/0000000", "1510000000"),
        ("+49 (0) 151 0000000", "1510000000"),
        ("0491234567", "1234567"),
        ("  Erika\tMusterfrau  ", "erika musterfrau"),
        ("Müller", "muller"),
        ("Straße", "strasse"),
        ("12345", "12345"),
        ("a b c", "a b c"),
        ("491234567", "1234567"),
        ("1234567", "1234567"),
        ("123456789012345", "123456789012345"),
        ("0123456789012345", "123456789012345"),
        (arabic("1510000000"), "1510000000"),
        ("(0151) 0000000", "0151 0000000"),  # must start with + or a digit to be a phone term
        (" 0151 0000000", "0151 0000000"),
        ("0151,0000000", "0151 0000000"),  # a comma is not a phone separator
        ("0151.0000000", "1510000000"),
        ("0151 0000000 abc", "0151 0000000 abc"),  # letters: a word term
        ("abc 1234567", "abc 1234567"),
        ("4123456789", "4123456789"),  # starts with 4, not with the prefix 49
        ("+4912345678", "12345678"),
    ],
)
def test_normalize_term_values(term: str, expected: str) -> None:
    assert normalize_term(term) == expected


@pytest.mark.parametrize(
    "term",
    ["0123456", "", "a b c d", "1234567890123456", "+", "   ", "___", "490123456", "+49 0 0 123456"],
)
def test_normalize_term_invalid(term: str) -> None:
    with pytest.raises(ValueError, match="^term invalid$"):
        normalize_term(term)


def test_phone_term_needs_at_least_seven_digits() -> None:
    assert normalize_term("123456") == "123456"  # 6 digits: a word term, not a phone term
    assert normalize_term("+123456") == "123456"
    assert normalize_term("1234567") == "1234567"


# ---- fold


def test_fold_rules() -> None:
    assert fold("A\tB\nC") == "a b c"
    assert fold("Eri​ka") == "erika"  # Cf
    assert fold("Eri­ka") == "erika"  # Cf
    assert fold("Musterfraú") == "musterfrau"  # Mn after NFKD
    assert fold("ＥＲ") == "er"  # NFKD, not NFC
    assert fold(arabic("0123456789")) == "0123456789"
    assert fold("①") == "1"  # NFKD turns a circled digit into a digit
    assert fold("Straße") == "strasse"
    assert fold("İ") == "i"  # NFKD first, then drop Mn, then casefold
    assert fold("a\x00b") == "a b"
    assert fold("a_b") == "a_b"
    assert fold("\ufb01") == "fi"  # one character that decomposes into two
    assert fold("a\ue000b") == "a\ue000b"  # Co is kept
    assert fold("a\ud800b") == "a\ud800b"  # Cs is kept
    assert fold("a\u0903b") == "a\u0903b"  # Mc is kept
    assert fold("a\u20ddb") == "a\u20ddb"  # Me is kept
    assert fold("a\u2028b") == "a\u2028b"  # Zl is kept


# ---- L3 / L6: word terms


@pytest.mark.parametrize(
    "text",
    [
        "Termin mit ERIKA  Musterfrau.",
        "Erika-Musterfrau",
        "Eri​ka Musterfrau",
        "Eri­ka Musterfrau",
        "Erika Musterfraú",
        "erika_musterfrau",
        "ＥＲＩＫＡ musterfrau",
        "x erika\nmusterfrau y",
    ],
)
def test_word_term_found(text: str) -> None:
    assert hit(text, "erika musterfrau")


@pytest.mark.parametrize("text", ["Erika", "Erik Amusterfrau", "erika x musterfrau", ""])
def test_word_term_not_found(text: str) -> None:
    assert not hit(text, "erika musterfrau")


def test_umlaut_spellings() -> None:
    assert hit("Erika Müller", "erika muller")
    assert hit("Erika Muller", "erika müller")
    assert not hit("Erika Mueller", "erika muller")  # owner lists both spellings (R-0g-9)


def test_window_sizes() -> None:
    assert hit("a b c", "a b c")
    assert hit("x a b c y", "a b c")
    assert not hit("a b x c", "a b c")
    assert list(candidates("a b c d")) == ["a", "a b", "a b c", "b", "b c", "b c d", "c", "c d", "d"]


# ---- L4 / L4b: phone terms

PHONE = "+49 151 000-0000"


@pytest.mark.parametrize(
    "text",
    [
        "ruf +49 (151) 000 0000 an",
        "0151-0000000",
        "ruf 0151 0000000 99 mal",
        "Zimmer 12 0151 0000000",
        "Tel 0151 0000000 / 0152 1111111",
        "+49 (0) 151 0000000",
        arabic("01510000000"),
        "0151–0000000",
        "0151\n0000000",
        "+49 151 0000000",
        "0151 - 0000000",
        "0151− 0000000",
        "0151.0000000",
        "0151,0000000",
    ],
)
def test_phone_found(text: str) -> None:
    assert hit(text, PHONE)


@pytest.mark.parametrize(
    "text",
    ["0151 0000001", "0151 abc 0000000", "0151 -- 0000000", "0151 ( ) 0000000", "0151_0000000", "151000000", ""],
)
def test_phone_not_found(text: str) -> None:
    assert not hit(text, PHONE)


def test_phone_term_entered_differently() -> None:
    assert hit("+49 151 0000000", "+49 (0) 151 0000000")
    assert hit("0151 0000000", "0049 151 0000000")


def test_candidate_digit_bounds() -> None:
    digits = "1234567890123456"
    found = list(candidates("12345678 90123456"))
    assert "1234567" in found
    assert "123456789012345" in found
    assert "234567890123456" in found
    assert digits not in found  # 16 digits
    assert "123456" not in found  # 6 digits
    assert list(candidates("1234 56")) == ["1234", "1234 56", "56"]  # 6 digits: windows only


def test_candidates_digit_gap_width() -> None:
    assert "1234567" in list(candidates("123 - 4567"))
    assert "1234567" not in list(candidates("123 -- 4567"))
    assert "1234567" in list(candidates("1234567"))
    assert "1234567" not in list(candidates("123_4567"))


def test_candidates_are_lazy() -> None:
    gen = candidates("a " * 3 + "1234567890")
    assert isinstance(gen, types.GeneratorType)
    assert next(gen) == "a"


def test_long_digit_run_is_not_expanded() -> None:
    assert has_long_run("7" * 4097)
    assert not has_long_run("7" * 4096)
    assert not has_long_run("7" * 4095 + " 7")
    assert has_long_run("7" * 4096 + " 7")  # joined by a gap: one run of 4097
    assert list(candidates("7" * 4097)) == ["7" * 4097]  # only its one-token window
    assert len(list(candidates("7" * 4096))) > 4096
    assert "1234567" in list(candidates("7" * 4097 + " abc 12345 67"))  # a long run does not hide a later run


# ---- L5: lines (reported line = line of the first character of the hit)


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        ("Musterweg 5 Musterhausen", {1}),
        ("x\nMusterweg 5\nMusterhausen", {2}),
        ("Musterweg\n5\nMusterhausen\nz\nMusterweg 5 Musterhausen", {1, 5}),
        ("a\r\nMusterweg 5 Musterhausen", {2}),
        ("a\nb\nc 0151 0000000 x", set()),
    ],
)
def test_hit_lines(text: str, lines: set[int]) -> None:
    found, _ = leakcheck._hit_lines(text, KEY, hashes_for("musterweg 5 musterhausen"))
    assert found == lines


def test_hit_line_of_phone_digit_run() -> None:
    found, long_run = leakcheck._hit_lines("a\nb\nTel 0151 0000000", KEY, hashes_for(PHONE))
    assert (found, long_run) == ({3}, False)
    found, _ = leakcheck._hit_lines("x 1\n0151 0000000", KEY, hashes_for(PHONE))
    assert found == {2}  # the hit starts at its first digit, not at the start of the run


def test_digest_is_hmac_sha256() -> None:
    assert digest(KEY, "x") == hmac.new(KEY, b"x", "sha256").hexdigest()
    assert digest(KEY, "x") != digest(bytes.fromhex("cd" * 32), "x")
    assert digest(KEY, "x") != digest(KEY, "y")
    assert len(digest(KEY, "\u00fc")) == 64


# ---- L7: configuration


def raises_config(env: dict[str, str] | None = None, env_file: str | None = None, secret: str = "") -> None:
    with pytest.raises(ConfigError) as info:
        load_config(env or {}, env_file)
    assert str(info.value) == "leak list unavailable"
    if secret:
        assert secret not in str(info.value)
        assert secret not in repr(info.value)


@pytest.mark.parametrize(
    ("key", "hashes"),
    [
        ("a" * 63, H64),
        ("g" * 64, H64),
        ("a" * 64 + "\n", H64),
        ("a" * 64, ""),
        ("a" * 64, "   "),
        ("a" * 64, H64[:63]),
        ("a" * 64, H64 + "," + H64[:63]),
        ("a" * 64, H64 + "x"),
        ("a" * 64, ",,"),
    ],
)
def test_load_config_env_invalid(key: str, hashes: str) -> None:
    raises_config({"MOSS_LEAK_KEY": key, "MOSS_LEAK_HASHES": hashes}, secret=key)


def test_load_config_env_missing() -> None:
    raises_config({})
    raises_config({"MOSS_LEAK_KEY": "a" * 64})
    raises_config({"MOSS_LEAK_HASHES": H64})


def test_load_config_env_valid() -> None:
    other = "f" * 64
    key, hashes = load_config({"MOSS_LEAK_KEY": "AB" * 32, "MOSS_LEAK_HASHES": f" {H64.upper()},\n{other}\t{H64} "})
    assert key == bytes.fromhex("ab" * 32)
    assert hashes == frozenset({H64, other})
    assert isinstance(hashes, frozenset)


def write_env(path: Path, text: str, mode: int = 0o600) -> str:
    path.write_text(text)
    path.chmod(mode)
    return str(path)


def test_load_config_env_file(tmp_path: Path) -> None:
    f = write_env(tmp_path / "e", f"# c\n\nMOSS_LEAK_KEY = {'ab' * 32}\nMOSS_LEAK_HASHES={H64}, {'cd' * 32}\n")
    key, hashes = load_config({"MOSS_LEAK_KEY": "zz", "MOSS_LEAK_HASHES": "zz"}, f)  # env is ignored
    assert key == bytes.fromhex("ab" * 32)
    assert hashes == frozenset({H64, "cd" * 32})
    assert load_key({}, f) == key


def test_load_key_needs_no_hashes(tmp_path: Path) -> None:
    f = write_env(tmp_path / "e", f"MOSS_LEAK_KEY={'ab' * 32}\n")
    assert load_key({}, f) == bytes.fromhex("ab" * 32)
    raises_config({}, f)
    with pytest.raises(ConfigError):
        load_key({}, str(tmp_path / "nothing"))


def test_env_file_rejects(tmp_path: Path) -> None:
    good = f"MOSS_LEAK_KEY={'ab' * 32}\nMOSS_LEAK_HASHES={H64}\n"
    raises_config(env_file=write_env(tmp_path / "a", good, 0o644))
    raises_config(env_file=write_env(tmp_path / "b", good, 0o640))
    raises_config(env_file=write_env(tmp_path / "c", good, 0o604))
    raises_config(env_file=str(tmp_path / "missing"))
    real = write_env(tmp_path / "real", good)
    link = tmp_path / "link"
    link.symlink_to(real)
    raises_config(env_file=str(link))
    raises_config(env_file=str(tmp_path))  # a directory
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo, 0o600)
    raises_config(env_file=str(fifo))  # must not block
    raises_config(env_file=write_env(tmp_path / "dup", good + f"MOSS_LEAK_KEY={'cd' * 32}\n"))
    raises_config(env_file=write_env(tmp_path / "noeq", good + "junk\n"), secret=H64)
    raises_config(env_file=write_env(tmp_path / "big", good + "#" * 70000))
    bad = tmp_path / "bin"
    bad.write_bytes(b"\xff\xfe" + good.encode())
    bad.chmod(0o600)
    raises_config(env_file=str(bad))
    assert stat.S_IMODE(os.stat(real).st_mode) == 0o600
    load_config({}, real)  # control: the same content with the right mode loads


@pytest.mark.parametrize("mode", [0o601, 0o602, 0o604, 0o610, 0o620, 0o640, 0o677])
def test_env_file_any_group_or_other_bit_is_refused(tmp_path: Path, mode: int) -> None:
    good = f"MOSS_LEAK_KEY={'ab' * 32}\nMOSS_LEAK_HASHES={H64}\n"
    raises_config(env_file=write_env(tmp_path / "e", good, mode))


def test_env_file_size_boundary(tmp_path: Path) -> None:
    good = f"MOSS_LEAK_KEY={'ab' * 32}\nMOSS_LEAK_HASHES={H64}\n"
    exact = good + "#" * (65536 - len(good))
    assert len(exact) == 65536
    load_config({}, write_env(tmp_path / "exact", exact))
    raises_config(env_file=write_env(tmp_path / "over", exact + "#"))


def test_env_file_lines(tmp_path: Path) -> None:
    good = f"MOSS_LEAK_KEY={'ab' * 32}\nMOSS_LEAK_HASHES={H64}\n"
    load_config({}, write_env(tmp_path / "a", "   # indented comment\n\t\n   \n" + good))
    load_config({}, write_env(tmp_path / "b", f"  MOSS_LEAK_KEY = {'ab' * 32}  \n  MOSS_LEAK_HASHES = {H64} \n"))
    raises_config(env_file=write_env(tmp_path / "c", good + "FOO=1=2\nFOO=3\n"))  # same name, values hold "="
    load_config({}, write_env(tmp_path / "d", good + "FOO=1=2\nBAR=3\n"))


def test_env_file_fifo_with_valid_content_is_refused(tmp_path: Path) -> None:
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo, 0o600)
    fd = os.open(fifo, os.O_RDWR)  # keeps the pipe open and holds content a reader could read
    try:
        os.write(fd, f"MOSS_LEAK_KEY={'ab' * 32}\nMOSS_LEAK_HASHES={H64}\n".encode())
        raises_config(env_file=str(fifo))
    finally:
        os.close(fd)


def test_git_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "git"
    fake.write_text("#!/bin/sh\nexec sleep 5\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(leakcheck, "GIT_TIMEOUT", 1)
    with pytest.raises(subprocess.TimeoutExpired):
        leakcheck._git(["log"])


def test_safe_keeps_printable_and_escapes_the_rest() -> None:
    assert leakcheck._safe("a b\u00fc\u20ac.txt") == "a b\u00fc\u20ac.txt"
    assert leakcheck._safe("a\nb\x00c\u200bd") == "a\\nb\\x00c\\u200bd"


def test_env_file_owner_is_checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = write_env(tmp_path / "e", f"MOSS_LEAK_KEY={'ab' * 32}\nMOSS_LEAK_HASHES={H64}\n")
    load_config({}, f)
    monkeypatch.setattr(os, "getuid", lambda: os.stat(f).st_uid + 1)
    raises_config(env_file=f)
