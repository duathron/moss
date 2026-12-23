"""Part 1d-2, task 2: grounding, special marks, the span rule and the input check (rows G1-G5, G8, G9, G11, G14, G16).

The oracles in this file are written here, not read from the code under test.
"""

import itertools
import json
import re
import time
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

import pytest
from time_corpus import (
    KNOWN_GAP,
    NOW_MORNING,
    NOWS,
    POSITIONS,
    PUNCTUATION,
    SEPARATORS,
    fill_cases,
    full_phrases,
    reads,
    sentence,
    spaced_variants,
    word_spans,
)

from moss import brain, parse
from moss.brain import TIME_NEAR, _View, ground, ground_pair, span_short, special_token
from moss.parse import Proposal, Unclear, proposal_of
from moss.scheduler import TZ
from moss.visible import HIDDEN

SPACES = re.compile(r"\s+")
NOW = datetime(2027, 1, 15, 10, 0, tzinfo=TZ)
SURROGATES = range(0xD800, 0xE000)
LIMIT_SECONDS = 20.0  # CPU time of the test itself: the other workers do not count


def norm(text: str) -> str:
    """The plan's normal form: NFKC, casefold, every run of white space as one space."""
    return SPACES.sub(" ", unicodedata.normalize("NFKC", text).casefold())


def span_of(message: str, literal: str) -> tuple[int, int]:
    """The expected span, found by `str.find` on the literal spelling (never on the model's string)."""
    i = message.find(literal)
    assert i >= 0, literal
    assert message.find(literal, i + 1) < 0, "the literal must be unique"
    return i, i + len(literal)


def g(message: str, candidate: str) -> tuple[int, int] | None:
    return ground(_View(message), candidate)


# ---- G1 ----------------------------------------------------------------------------------------------------------

LIGATURE = "ﬁ"
G1 = [
    ("Die STRASSE ist weit", "Straße", "STRASSE"),
    ("Die Straße ist weit", "STRASSE", "Straße"),
    ("Die Straße ist weit", "strasse", "Straße"),
    (f"ein {LIGATURE}lm", "film", f"{LIGATURE}lm"),
    (f"ein {LIGATURE}-lm", "fi", LIGATURE),
    ("Herr Müller", "Müller", "Müller"),
    ("Herr Müller", "Müller", "Müller"),
    ("Nach İstanbul", "i̇stanbul", "İstanbul"),
    ("Zahnarzt  um  15\tUhr", "um 15 Uhr", "um  15\tUhr"),
    ("x   Zahnarzt   y", " Zahnarzt ", "Zahnarzt"),
    ("Der ZAHNARZT kommt", "zahnarzt", "ZAHNARZT"),
    ("Der zahnarzt kommt", "ZAHNARZT", "zahnarzt"),
]


@pytest.mark.parametrize(("message", "candidate", "literal"), G1)
def test_g1_the_span_is_the_message_spelling(message: str, candidate: str, literal: str) -> None:
    assert g(message, candidate) == span_of(message, literal)


G1_NONE = [
    (f"ein {LIGATURE}lm", "ilm"),  # one letter of a ligature
    (f"ein {LIGATURE}lm", "f"),
    ("Herr Müller", "Mu"),  # a base letter from its combining mark
    ("Herr Müller", "u"),
    ("Nach İstanbul", "istanbul"),  # the dotted capital I is two characters after folding
    ("Die Maße", "s"),  # `ß` is `ss`: half of it is not a match
    ("Die Maße", "mas"),
    ("Die Straße", "Stras"),
]


@pytest.mark.parametrize(("message", "candidate"), G1_NONE)
def test_g1_a_candidate_that_cuts_a_character_is_no_match(message: str, candidate: str) -> None:
    assert g(message, candidate) is None


def test_g1_the_span_is_in_message_indices_not_in_the_normal_form() -> None:
    message = f"ein {LIGATURE}lm und mehr"
    i, j = span_of(message, f"{LIGATURE}lm")
    assert (j - i, len(norm(message[i:j]))) == (3, 4)
    assert g(message, "film") == (i, j)


# ---- G2 ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "candidate", "expected"),
    [
        ("aaa", "aa", None),  # overlapping places count: `str.count` would say one
        ("ab ab", "ab", None),
        ("x aa y", "aa", (2, 4)),
        ("xaay", "aa", None),  # a piece in the middle of a word cuts the word (fix round r1, F2)
        ("Zahnarztpraxis", "Zahnarzt", None),  # the start of a longer word cuts it
        ("Zahnarzt", "Zahnarzt", (0, 8)),
        ("ab-ca-b", "ca", (3, 5)),
        ("abcab", "ca", None),
        ("a a a", "a a", None),
    ],
)
def test_g2_exactly_one_place(message: str, candidate: str, expected: tuple[int, int] | None) -> None:
    assert g(message, candidate) == expected


# ---- G3: every short message over the character classes against a brute-force oracle -----------------------------

CLASSES = ("a", "A", "ß", "s", "S", LIGATURE, "i", "̇", "̈", " ", " ", "\t")
LONGEST = 5


def oracle_table(m: str) -> dict[str, list[tuple[int, int]]]:
    """Every span of `m` that has no white space at its ends, lies on normalisation boundaries, by its normal form."""
    full = norm(m)
    table: dict[str, list[tuple[int, int]]] = {}
    for i, first in enumerate(m):
        if first.isspace():
            continue
        before = norm(m[:i])
        for j in range(i + 1, len(m) + 1):
            if m[j - 1].isspace():
                continue
            mid = norm(m[i:j])
            if before + mid + norm(m[j:]) == full:
                table.setdefault(mid, []).append((i, j))
    return table


def candidates_of(m: str) -> set[str]:
    subs = {m[i:j] for i in range(len(m)) for j in range(i, len(m) + 1)}
    extra: set[str] = set()
    for c in subs:
        extra.update({c.swapcase(), c.replace("ß", "ss"), c.strip(), c + "x"})
    return subs | extra | {"x", "ss", "fi", "i̇", "̇", "ä"}


def expected_for(table: dict[str, list[tuple[int, int]]], candidate: str, m: str) -> tuple[int, int] | None:
    """The one place of the candidate, unless it starts after or ends before a letter or digit (fix round r1, F2)."""
    wanted = norm(candidate).strip()
    if not wanted:
        return None
    found = table.get(wanted, [])
    if len(found) != 1:
        return None
    i, j = found[0]
    if (i > 0 and m[i - 1].isalnum()) or (j < len(m) and m[j].isalnum()):
        return None
    return found[0]


def run_corpus(messages: list[str]) -> tuple[int, int, Counter[str]]:
    cases = 0
    hits = 0
    classes: Counter[str] = Counter()
    for m in messages:
        view = _View(m)
        table = oracle_table(m)
        for c in candidates_of(m):
            cases += 1
            want = expected_for(table, c, m)
            got = ground(view, c)
            assert got == want, (m, c, want, got)
            hits += got is not None
            for cls in CLASSES:
                if cls in m and cls in c:
                    classes[cls] += 1
    return cases, hits, classes


def all_messages(length: int) -> list[str]:
    return ["".join(p) for p in itertools.product(CLASSES, repeat=length)]


def test_g3_every_message_up_to_the_longest_against_the_oracle() -> None:
    started = time.thread_time()
    messages = ["".join(p) for n in range(1, LONGEST) for p in itertools.product(CLASSES, repeat=n)]
    cases, hits, classes = run_corpus(messages)
    elapsed = time.thread_time() - started
    print(f"G3 (length 1-{LONGEST - 1}): {len(messages)} messages, {cases} cases, {hits} hits, {elapsed:.1f} s")
    print(f"G3 per class: {dict(classes)}")
    assert elapsed < LIMIT_SECONDS
    assert all(classes[c] > 1000 for c in CLASSES)
    assert hits > 1000 and cases > 100000


@pytest.mark.parametrize("first", CLASSES, ids=[f"U+{ord(c):04X}" for c in CLASSES])
def test_g3_the_longest_messages_by_first_class(first: str) -> None:
    started = time.thread_time()
    messages = [first + "".join(p) for p in itertools.product(CLASSES, repeat=LONGEST - 1)]
    cases, hits, _ = run_corpus(messages)
    elapsed = time.thread_time() - started
    print(f"G3 (length {LONGEST}, first U+{ord(first):04X}): {len(messages)} messages, {cases} cases, {elapsed:.1f} s")
    assert elapsed < LIMIT_SECONDS
    assert hits > 0


# ---- G4 ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "candidate"),
    [
        ("Zahnarzt", ""),
        ("Zahnarzt", "   "),
        ("Zahnarzt", " \t "),
        ("Zahn", "Zahnarzt"),  # longer than the message
        ("", "Zahnarzt"),
        ("", ""),
        ("̈̈", "a"),  # a message of combining marks only
        ("ä", "̈"),  # a candidate of a combining mark that is part of one character
        ("ä", "̈"),
    ],
)
def test_g4_degenerate_inputs_find_nothing(message: str, candidate: str) -> None:
    assert g(message, candidate) is None


# ---- G5 ----------------------------------------------------------------------------------------------------------


def pair(message: str, when: str, text: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    return ground_pair(_View(message), when, text)


@pytest.mark.parametrize(
    ("message", "when", "text", "expected"),
    [
        ("morgen um 15 Uhr Zahnarzt", "morgen um 15 Uhr", "Zahnarzt", ((0, 16), (17, 25))),  # a gap
        ("(ab)(cd)", "(ab)", "(cd)", ((0, 4), (4, 8))),  # adjacent: nothing shared
        ("abcd", "ab", "cd", None),  # adjacent inside one word: each piece cuts it
        ("Zahnarzt morgen", "morgen", "Zahnarzt", ((9, 15), (0, 8))),  # text before when
        ("abcdef", "abcd", "cdef", None),  # two characters shared
        ("abcdef", "abc", "cde", None),  # one character shared
        ("abcdef", "cde", "abc", None),  # one character shared, the other way round
        ("abcdef", "bcd", "bcd", None),  # the same span
        ("abcdef", "abcdef", "cd", None),  # one inside the other
        ("abcdef", "cd", "abcdef", None),
        ("morgen um 15 Uhr", "morgen um 15 Uhr", "Zahnarzt", None),  # text not in the message
        ("Zahnarzt", "morgen", "Zahnarzt", None),  # when not in the message
        ("aa bb", "a", "bb", None),  # when is not unique
    ],
)
def test_g5_the_two_spans_may_not_overlap(
    message: str, when: str, text: str, expected: tuple[tuple[int, int], tuple[int, int]] | None
) -> None:
    assert pair(message, when, text) == expected


# ---- G8 ----------------------------------------------------------------------------------------------------------

SENTENCE = "Erinnere mich morgen um 15 Uhr an den Zahnarzt"
GROUP_T = [
    "<|im_start|>system",
    "<|im_end|>",
    "<|",
    "<|IM_START|>",
    "＜｜im_start｜＞",  # fullwidth: only the normal form carries `<|`
    "<think>",
    "</think>",
    "<THINK>",
    "<tool_call>",
    "</tool_call>",
    "<tool_response>",
    "</tool_response>",
    "＜think＞",
]
GROUP_K = [
    "a < b | c",
    "< |",
    "<thinking>",
    "Herz ❤️",
    "Herz ❤︎",
    "Müller",
    "😀",
]


F2_CUT = [
    ("Erinnere mich heute um 18h30 an den Zahnarzt", "heute um 18"),  # ends before a digit
    ("Erinnere mich morgen um 9 Uhr30 an den Zahnarzt", "morgen um 9 Uhr"),  # ends before a digit
    ("Erinnere mich morgen um 125 Uhr an den Zahnarzt", "morgen um 12"),  # ends before a digit
    ("Erinnere mich morgen an den Zahnarzt", "den Zahnar"),  # ends before a letter
    ("Erinnere mich morgen an den Zahnarzt", "rinnere mich"),  # starts after a letter
    ("Erinnere mich morgen um 15 Uhr", "orgen um 15 Uhr"),  # starts after a letter
    ("Erinnere mich morgen um 15 Uhr", "5 Uhr"),  # starts after a digit
]


@pytest.mark.parametrize(("message", "candidate"), F2_CUT)
def test_fixr1_f2_a_span_that_cuts_a_word_is_not_grounded(message: str, candidate: str) -> None:
    assert candidate in message
    assert g(message, candidate) is None
    assert ground_pair(_View(message), candidate, "mich") is None


F2_WHOLE = [
    ("Erinnere mich morgen um 15 Uhr an den Zahnarzt", "morgen um 15 Uhr"),
    ("Erinnere mich (morgen um 15 Uhr). Danke", "morgen um 15 Uhr"),
    ("Erinnere mich morgen um 15 Uhr, bitte", "morgen um 15 Uhr"),
    ("Erinnere mich morgen um 15.30 Uhr", "morgen um 15"),  # a full stop is no letter or digit
    ("morgen", "morgen"),
]


@pytest.mark.parametrize(("message", "candidate"), F2_WHOLE)
def test_fixr1_f2_a_span_between_non_word_characters_is_still_grounded(message: str, candidate: str) -> None:
    assert g(message, candidate) == span_of(message, candidate)


def test_fixr1_f2_the_cut_of_either_piece_refuses_the_pair() -> None:
    message = "Erinnere mich morgen um 15 Uhr an den Zahnarzt"
    view = _View(message)
    assert ground_pair(view, "morgen um 15 Uhr", "den Zahnarzt") is not None
    assert ground_pair(view, "morgen um 15 Uhr", "den Zahnar") is None
    assert ground_pair(view, "orgen um 15 Uhr", "den Zahnarzt") is None


def hidden_runs() -> list[tuple[int, int]]:
    """First and last effective character of every run of `HIDDEN` (derived from the set, not typed)."""
    points = sorted(ord(c) for c in HIDDEN)
    runs: list[tuple[int, int]] = []
    for cp in points:
        if runs and cp == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], cp)
        else:
            runs.append((cp, cp))
    return runs


def group_u() -> list[str]:
    ends = sorted({cp for run in hidden_runs() for cp in run})
    extra = [0xE0041, 0x200B, 0x202E, 0x00AD, 0x2060]
    return [SENTENCE.replace("morgen", f"mor{chr(cp)}gen") for cp in ends + extra]


def test_g8_group_sizes() -> None:
    assert len(hidden_runs()) == 11
    assert len(group_u()) == 16 + 5
    print(f"G8 groups: T {len(GROUP_T)}, U {len(group_u())}, K {len(GROUP_K)}")


@pytest.mark.parametrize("message", GROUP_T)
def test_g8_group_t_marks(message: str) -> None:
    assert special_token(_View(message)) is True


@pytest.mark.parametrize("message", group_u(), ids=lambda m: f"U+{ord(m[len('Erinnere mich mor')]):04X}")
def test_g8_group_u_invisible(message: str) -> None:
    assert special_token(_View(message)) is True


@pytest.mark.parametrize("message", GROUP_K)
def test_g8_group_k_nothing(message: str) -> None:
    assert special_token(_View(message)) is False


def test_g8_every_marker_has_a_case() -> None:
    assert brain.SPECIAL_MARKERS
    for marker in brain.SPECIAL_MARKERS:
        assert any(marker in case.casefold() or marker in norm(case) for case in GROUP_T), marker
        assert special_token(_View(f"Erinnere mich {marker} morgen")) is True


def test_g8_a_plain_sentence_is_no_special_token() -> None:
    assert special_token(_View(SENTENCE)) is False


# ---- G9 ----------------------------------------------------------------------------------------------------------

AT = datetime(2027, 1, 16, 15, 0, tzinfo=TZ)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Zahnarzt.", "Zahnarzt"),
        ("Zahnarzt..", "Zahnarzt."),
        ("Zahnarzt!", "Zahnarzt"),
        ("Zahnarzt!!", "Zahnarzt!"),
        ("  Zahnarzt  ", "Zahnarzt"),
        (" Zahnarzt. ", "Zahnarzt."),  # the end mark is taken before the white space is stripped
        ("den Zahnarzt", "den Zahnarzt"),
        ("Zahnarzt?", "Zahnarzt?"),  # only `.` and `!` are end marks
        ("Zahnarzt,", "Zahnarzt,"),
    ],
)
def test_g9_proposal_of_cuts_one_end_mark(text: str, expected: str) -> None:
    assert proposal_of(AT, text) == Proposal(AT, expected)


@pytest.mark.parametrize("text", ["", "   ", ".", "!", "Zahn​arzt", "Zahn‮arzt", "Zahnarzt︁", "́"])
def test_g9_proposal_of_refuses_what_text_ok_refuses(text: str) -> None:
    assert proposal_of(AT, text) == Unclear("text")


GOLDEN = Path(__file__).parent / "data" / "golden_parse.json"


def test_g9_parse_is_byte_equal_to_the_base_on_the_golden_sentences() -> None:
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert data["base_sha"] and len(data["cases"]) >= 100
    now = datetime.fromisoformat(data["now"])
    for message, want in data["cases"]:
        got = parse.parse(message, now)
        shape = (
            None
            if got is None
            else ["unclear", got.missing]
            if isinstance(got, Unclear)
            else ["proposal", got.at.isoformat(), got.text]
        )
        assert shape == want, message


# ---- G11: every code point through the view and the search -------------------------------------------------------

CHUNK = 0x10000
CHUNKS = [(lo, min(lo + CHUNK, 0x110000)) for lo in range(0, 0x110000, CHUNK)]


def check_view(message: str, view: _View) -> None:
    n = len(view.norm)
    assert view.norm == norm(message)
    assert len(view._starts) == len(view._ends) == n
    prev_start = prev_end = 0
    for k in range(n):
        s, e = view._starts[k], view._ends[k]
        assert 0 <= s < e <= len(message)
        assert s >= prev_start and e >= prev_end, (k, message)
        prev_start, prev_end = s, e


def check_ground(message: str, view: _View, candidate: str) -> None:
    got = ground(view, candidate)
    if got is None:
        return
    i, j = got
    assert 0 <= i < j <= len(message)
    assert norm(message[i:j]) == norm(candidate).strip(), (message, candidate, got)


@pytest.mark.parametrize(("lo", "hi"), CHUNKS, ids=[f"{lo:05X}" for lo, _ in CHUNKS])
def test_g11_every_code_point_through_the_view_and_the_search(lo: int, hi: int) -> None:
    started = time.thread_time()
    count = 0
    for cp in range(lo, hi):
        if cp in SURROGATES:
            continue
        c = chr(cp)
        for message in ("a" + c + "b", "x " + c + " y"):
            count += 1
            view = _View(message)
            check_view(message, view)
            for cand in {message, *message, "ab"}:
                check_ground(message, view, cand)
    elapsed = time.thread_time() - started
    print(f"G11 {lo:05X}-{hi:05X}: {count} messages, {elapsed:.1f} s")
    assert elapsed < LIMIT_SECONDS


def test_g11_the_chunks_cover_every_code_point_once() -> None:
    covered = [cp for lo, hi in CHUNKS for cp in range(lo, hi)]
    assert covered == list(range(0x110000))


# ---- G14: the span rule at its borders ---------------------------------------------------------------------------


def ss(message: str, literal: str) -> bool:
    i = message.find(literal)
    assert i >= 0
    return span_short(message, i, i + len(literal))


def test_g14_a_day_word_at_the_far_end_does_not_wrap_around() -> None:
    assert ss("Morgen um 15 Uhr erinnere mich an die Sitzung am Samstag", "Morgen um 15 Uhr") is False  # (a)


def test_g14_a_day_word_far_to_the_left_is_not_near() -> None:
    assert ss("Heute: erinnere mich an den Zahnarzt um 15 Uhr", "um 15 Uhr") is False  # (b)


def test_g14_the_whole_message_and_the_one_word_message() -> None:
    assert ss("um 15 Uhr", "um 15 Uhr") is False  # (c)
    assert ss("um 15 Uhr", "15") is False  # `um` and `Uhr` are no neighbours since v6
    assert ss("Uhr", "Uhr") is False  # (f)


@pytest.mark.parametrize("literal", ["15 Uh", "5 Uhr", "m 15"])
def test_g14_a_span_inside_a_word_takes_the_word_whole(literal: str) -> None:
    assert ss("Erinnere mich morgen um 15 Uhr an X", literal) is True  # (d)


def test_g14_a_span_inside_a_word_never_counts_that_word_as_a_neighbour() -> None:
    assert ss("Erinnere mich Montagmorgen an X", "morgen") is False  # the touched word is the span itself
    assert ss("Erinnere mich morgen Zahnarzt an X", "arz") is True  # `morgen` is left of the word `Zahnarzt`


def test_g14_nbsp_and_double_white_space() -> None:
    assert ss("Erinnere mich morgen  um 15 Uhr an X", "um 15 Uhr") is True  # (e)
    assert ss("Erinnere mich morgen  um 15 Uhr an X", "um 15 Uhr") is True


def test_g14_um_uhr_and_am_are_no_neighbours() -> None:
    assert ss("Erinnere mich an die Sitzung um 15 Uhr", "15 Uhr") is False
    assert ss("Erinnere mich am Dienstag nicht", "Erinnere mich") is True  # a weekday is
    assert ss("Erinnere mich in der Schule um 9 Uhr an X", "9 Uhr") is False


def test_g14_the_word_limit() -> None:
    near = "morgen a b c um 15 Uhr"  # `morgen` is the fourth word left of the span
    assert TIME_NEAR == 4
    assert ss(near, "um 15 Uhr") is True
    assert ss("morgen a b c d um 15 Uhr", "um 15 Uhr") is False


def is_word_oracle(c: str) -> bool:
    return unicodedata.category(c)[0] in "LMN"


@pytest.mark.parametrize(("lo", "hi"), CHUNKS, ids=[f"{lo:05X}" for lo, _ in CHUNKS])
def test_g14_g_the_word_rule_and_every_separator(lo: int, hi: int) -> None:
    started = time.thread_time()
    head, tail = "Erinnere mich an den Zahnarzt morgen", "um 15 Uhr"
    separators = 0
    for cp in range(lo, hi):
        if cp in SURROGATES:
            continue
        c = chr(cp)
        assert brain._is_word_char(c) == is_word_oracle(c), hex(cp)
        if not is_word_oracle(c):
            separators += 1
            message = head + c + tail
            assert span_short(message, len(head) + 1, len(message)) is True, hex(cp)
    elapsed = time.thread_time() - started
    print(f"G14g {lo:05X}-{hi:05X}: {separators} separators, {elapsed:.1f} s")
    assert elapsed < LIMIT_SECONDS


# ---- G16: the span rule against the real parser ------------------------------------------------------------------


def cases_of(position: str, now: datetime) -> tuple[Counter[str], list[str], list[str]]:
    counts: Counter[str] = Counter()
    unsafe: list[str] = []
    wrong_on_full: list[str] = []
    for phrase in full_phrases(now):
        want = reads(phrase, now)
        for text, words in spaced_variants(phrase):
            gaps = text != phrase
            sep = "plain"
            if gaps:
                sep = next((s for s in SEPARATORS if s in text), "?")
            spans = None
            for punct in PUNCTUATION:
                s, start = sentence(position, text, punct)
                if spans is None:
                    spans = word_spans(text, words)
                k = len(words)
                for a in range(k):
                    for b in range(a + 1, k + 1):
                        i, j = start + spans[a][0], start + spans[b - 1][1]
                        short = span_short(s, i, j)
                        counts["spans"] += 1
                        counts[f"punct {punct!r}"] += 1
                        counts[f"sep {sep!r}"] += 1
                        if (a, b) == (0, k):
                            counts["full"] += 1
                            if short:
                                wrong_on_full.append(s)
                            continue
                        got = reads(s[i:j], now)
                        if got is None:
                            continue
                        counts["readable"] += 1
                        if got != want:
                            counts["dangerous"] += 1
                            if not short:
                                unsafe.append(f"{s!r} [{i}:{j}]")
                        elif short:
                            counts["harmless alarm"] += 1
    return counts, unsafe, wrong_on_full


@pytest.mark.parametrize("position", POSITIONS)
@pytest.mark.parametrize("now", NOWS, ids=["10h", "21h"])
def test_g16_no_dangerous_part_of_a_time_phrase_passes(position: str, now: datetime) -> None:
    started = time.thread_time()
    counts, unsafe, wrong_on_full = cases_of(position, now)
    elapsed = time.thread_time() - started
    print(f"G16 {position} {now:%H}h: {dict(counts)} in {elapsed:.1f} s")
    assert unsafe == []
    assert wrong_on_full == []
    assert counts["readable"] > 0 and counts["dangerous"] > 0 and counts["full"] > 0
    for punct in PUNCTUATION:
        assert counts[f"punct {punct!r}"] > 0
    for sep in ("plain", *SEPARATORS):
        assert counts[f"sep {sep!r}"] > 0
    assert elapsed < LIMIT_SECONDS


def test_g16_day_part_fillers_between_the_day_word_and_the_time() -> None:
    cases = list(fill_cases())
    wrong = [(s, i, j) for s, i, j in cases if not span_short(s, i, j)]
    print(f"G16 fillers: {len(cases)} cases")
    assert len(cases) > 2000
    assert wrong == []


def test_g16_the_known_gap_is_pinned_as_a_residual() -> None:
    """Restpunkt R-1d2-17, class G: a day word farther than `TIME_NEAR` words away is not seen."""
    message, literal = KNOWN_GAP
    assert ss(message, literal) is False
    assert ss(message.replace("gegen kurz vor Ende", "gegen Ende"), literal) is True


G12_FIXED = [
    # (sentence, span literal, expected)
    ("Erinnere mich morgen um 15 Uhr an den Zahnarzt", "um 15 Uhr", True),
    ("Erinnere mich um 15 Uhr morgen an den Zahnarzt", "um 15 Uhr", True),
    ("Erinnere mich um 15 Uhr am Samstag an die Sitzung", "um 15 Uhr", True),
    ("Erinnere mich an den Zahnarzt morgen um 15 Uhr.", "um 15 Uhr", True),
    ("Erinnere mich an den Zahnarzt morgen um 15 Uhr!", "um 15 Uhr", True),
    ("Erinnere mich an den Zahnarzt morgen um 15 Uhr?", "um 15 Uhr", True),
    ("Erinnere mich morgen, um 15 Uhr an den Zahnarzt", "um 15 Uhr", True),
    ("Erinnere mich morgen - um 15 Uhr an den Zahnarzt", "um 15 Uhr", True),
    ("Erinnere mich morgen früh um 7 Uhr an den Zahnarzt", "um 7 Uhr", True),
    ("Erinnere mich heute Abend um 20 Uhr an den Zahnarzt", "um 20 Uhr", True),
    ("Erinnere mich morgen Abend um 8 an den Zahnarzt", "um 8", True),
    ("Erinnere mich morgen, also am Freitag, um 15 Uhr an den Zahnarzt", "um 15 Uhr", True),
    ("Erinnere mich morgen, also am Samstag, um 15 Uhr an den Zahnarzt", "um 15 Uhr", True),
    ("Erinnere mich morgen gegen Abend um 6 Uhr an den Zahnarzt", "um 6 Uhr", True),
    ("Erinnere mich morgen am späten Nachmittag um 15 Uhr an den Zahnarzt", "um 15 Uhr", True),
    ("Erinnere mich 16.01.2027 um 15 Uhr an den Zahnarzt", "um 15 Uhr", True),
    ("Erinnere mich MORGEN um 15 Uhr an den Zahnarzt", "um 15 Uhr", True),
    ("Kannst du mich ｍｏｒｇｅｎ um 15 Uhr an den Zahnarzt erinnern?", "um 15 Uhr", True),
    ("Kannst du mich am １６.０１. um 15 Uhr an den Zahnarzt erinnern?", "um 15 Uhr", True),
    ("Kannst du mich übermorgen um 15 Uhr an den Zahnarzt erinnern?", "um 15 Uhr", True),
    ("Erinnere mich morgen um 15 Uhr an Sport um 9 Uhr", "um 9 Uhr", True),
    ("Erinnere mich um 15 Uhr an den Zahnarzt", "um 15 Uhr", False),
    ("Erinnere mich morgen um 15 Uhr an den Zahnarzt", "morgen um 15 Uhr", False),
    ("Erinnere mich morgen um 15 Uhr an die Sitzung um 9 Uhr", "um 9 Uhr", False),  # the time conflict stays
]
TRENNER = [
    "…",
    ".",
    "|",
    "+",
    "*",
    "_",
    "😀",
    "~",
    "&",
    "=",
    "\\",
    "´",
    "@",
    "#",
    "'",
    "-",
    ",",
    " - ",
    ". ",
    " ",
    "​",
    "\n",
]


@pytest.mark.parametrize(("message", "literal", "expected"), G12_FIXED)
def test_g16_the_fixed_counter_cases(message: str, literal: str, expected: bool) -> None:
    assert ss(message, literal) is expected


@pytest.mark.parametrize("sep", TRENNER)
def test_g16_every_separator_of_the_fixed_list(sep: str) -> None:
    assert ss(f"Erinnere mich an den Zahnarzt morgen{sep}um 15 Uhr", "um 15 Uhr") is True


NORMAL_SENTENCES = [
    ("Erinnere mich morgen um 15 Uhr an den Zahnarzt", "morgen um 15 Uhr"),
    ("Erinnere mich heute um 17 Uhr an die Wäsche", "heute um 17 Uhr"),
    ("Erinnere mich übermorgen um 8 Uhr an den Elternabend", "übermorgen um 8 Uhr"),
    ("Erinnere mich am Samstag um 9 Uhr an das Training", "am Samstag um 9 Uhr"),
    ("Erinnere mich Montag um 7 Uhr an die Brotdosen", "Montag um 7 Uhr"),
    ("Erinnere mich am 16.01. um 12 Uhr an den Anruf bei Oma", "am 16.01. um 12 Uhr"),
    ("Erinnere mich 17.01.2027 um 18 Uhr an das Abendessen", "17.01.2027 um 18 Uhr"),
    ("Erinnere mich in 2 Stunden an die Tabletten", "in 2 Stunden"),
    ("Erinnere mich in einer Stunde an die Tonne", "in einer Stunde"),
    ("Erinnere mich in 30 Minuten an den Kuchen", "in 30 Minuten"),
    ("Erinnere mich um 15 Uhr an den Zahnarzt", "um 15 Uhr"),
    ("Erinnere mich um 17:30 Uhr an den Anruf", "um 17:30 Uhr"),
    ("Erinnere mich morgen 15:30 an die Sitzung", "morgen 15:30"),
    ("Bitte erinnere mich morgen um 15 Uhr an den Zahnarzt.", "morgen um 15 Uhr"),
    ("Kannst du mich morgen um 15 Uhr an den Zahnarzt erinnern?", "morgen um 15 Uhr"),
    ("Kannst du mich heute um 20 Uhr an die Tabletten erinnern?", "heute um 20 Uhr"),
    ("Kannst du mich um 8 Uhr an die Schulbrote erinnern?", "um 8 Uhr"),
    ("Morgen um 15 Uhr: erinnere mich an den Zahnarzt", "Morgen um 15 Uhr"),
    ("Erinnere mich an den Zahnarzt morgen um 15 Uhr", "morgen um 15 Uhr"),
    ("Erinnere mich an die Wäsche heute um 17 Uhr!", "heute um 17 Uhr"),
    ("Erinnere mich an die Tabletten um 20 Uhr", "um 20 Uhr"),
    ("Erinnere mich in 3 Tagen an den Müll", "in 3 Tagen"),
    ("Erinnere mich Montag um 7 Uhr an Zimmer 12 aufräumen", "Montag um 7 Uhr"),
    ("Erinnere mich an die Oma Muster morgen um 9 Uhr", "morgen um 9 Uhr"),
]
NORMAL_ALARMS = {"Erinnere mich Montag um 7 Uhr an Zimmer 12 aufräumen"}


def test_g16_normal_sentences_with_the_right_full_when() -> None:
    assert len(NORMAL_SENTENCES) == 24
    alarms = {m for m, w in NORMAL_SENTENCES if ss(m, w)}
    assert alarms == NORMAL_ALARMS


# The sentences the code does not understand, each with the right full `when` (the population of the false alarm).
POP_WHENS = [
    "morgen um 15 Uhr",
    "übermorgen um 8 Uhr",
    "Samstag um 9 Uhr",
    "am Sonntag um 18 Uhr",
    "16.01.2027 um 15 Uhr",
    "17.01. um 7 Uhr",
    "heute um 17 Uhr",
    "um 15 Uhr",
    "um 17:30 Uhr",
    "in 2 Stunden",
    "in 3 Tagen",
    "morgen 15:30",
]
POP_PLAIN = ["den Zahnarzt", "die Wäsche", "das Training", "die Tabletten", "den Elternabend", "die Tonne"]
POP_DIGIT_OR_DAY = ["Zimmer 12", "die Sitzung am Samstag", "Bus 7", "den Zahnarzt am Montag"]
POP_NONE_TEMPLATES = (
    "Kannst du mich {w} an {t} erinnern?",
    "Könntest du mich {w} an {t} erinnern?",
    "Würdest du mich {w} an {t} erinnern?",
    "Magst du mich {w} an {t} erinnern?",
)
POP_U_TIME_TEMPLATES = ("Erinnere mich an {t} {w}", "Bitte erinnere mich an {t} {w}")
POP_FALSE_ALARMS_PINNED = 192  # the measured number of the run (printed by the test); more is a regression


def population() -> list[tuple[str, str, bool]]:
    out = []
    for w in POP_WHENS:
        for t in POP_PLAIN + POP_DIGIT_OR_DAY:
            has = t in POP_DIGIT_OR_DAY
            for template in POP_NONE_TEMPLATES + POP_U_TIME_TEMPLATES:
                out.append((template.format(w=w, t=t), w, has))
    return out


def test_g16_the_false_alarm_on_sentences_the_code_does_not_understand() -> None:
    sentences = population()
    kinds: Counter[str] = Counter()
    alarms = Counter()
    for message, w, has in sentences:
        got = parse.parse(message, NOW_MORNING)
        kind = "NONE" if got is None else "U_TIME" if got == Unclear("time") else "other"
        kinds[kind] += 1
        assert kind in ("NONE", "U_TIME"), message
        if ss(message, w):
            alarms["with" if has else "without"] += 1
    total = alarms["with"] + alarms["without"]
    print(f"G16 population: {len(sentences)} sentences {dict(kinds)}, false alarms {total} {dict(alarms)}")
    assert alarms["without"] == 0  # a text with neither a digit nor a day word never alarms
    assert total <= POP_FALSE_ALARMS_PINNED
    assert kinds["NONE"] > 0 and kinds["U_TIME"] > 0


# ---- fix round r3: pins for the gaps the mutation sweep found ----------------------------------------------------


def test_fixr3_g3_the_text_right_before_the_time_without_a_gap_is_adjacent_not_overlapping() -> None:
    assert pair("(cd)(ab)", "(ab)", "(cd)") == ((4, 8), (0, 4))


def _marks_ending_in_a_bracket() -> list[str]:
    return [marker for marker in brain.SPECIAL_MARKERS if marker.endswith(">")]


def test_fixr3_g2_the_markers_that_end_in_a_bracket_are_not_empty() -> None:
    assert "<think>" in _marks_ending_in_a_bracket()
    assert "<|" not in _marks_ending_in_a_bracket()


@pytest.mark.parametrize("marker", _marks_ending_in_a_bracket())
@pytest.mark.parametrize("form", ["lower", "upper"])
def test_fixr3_g2_a_mark_followed_by_a_combining_mark_is_a_special_token(marker: str, form: str) -> None:
    """The bracket and the combining slash join to `≯` in the normal form; only the raw message still holds the mark."""
    shown = marker if form == "lower" else marker.upper()
    message = shown + "̸ hallo"
    assert "≯" in _View(message).norm  # `>` + U+0338 composed: the normal form no longer holds the mark
    assert special_token(_View(message)) is True
