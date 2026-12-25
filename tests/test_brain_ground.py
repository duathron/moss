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
from moss.brain import _View, ground, ground_pair, span_short
from moss.parse import Proposal, Unclear, proposal_of
from moss.scheduler import TZ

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


# ---- G1 --------------------------------------------------------------------------------------------------------------

LIGATURE = "ﬁ"
G1 = [
    ("Die Straße ist weit", "STRASSE", "Straße"),
    ("Nach İstanbul", "i̇stanbul", "İstanbul"),
    ("Zahnarzt  um  15\tUhr", "um 15 Uhr", "um  15\tUhr"),
]


@pytest.mark.parametrize(("message", "candidate", "literal"), G1)
def test_g1_the_span_is_the_message_spelling(message: str, candidate: str, literal: str) -> None:
    assert g(message, candidate) == span_of(message, literal)


G1_NONE = [
    (f"ein {LIGATURE}lm", "ilm"),  # one letter of a ligature
    ("Herr Müller", "Mu"),  # a base letter from its combining mark
    ("Nach İstanbul", "istanbul"),  # the dotted capital I is two characters after folding
    ("Die Maße", "s"),  # `ß` is `ss`: half of it is not a match
]


@pytest.mark.parametrize(("message", "candidate"), G1_NONE)
def test_g1_a_candidate_that_cuts_a_character_is_no_match(message: str, candidate: str) -> None:
    assert g(message, candidate) is None


# ---- G2 --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "candidate", "expected"),
    [
        ("aaa", "aa", None),  # overlapping places count: `str.count` would say one
        ("xaay", "aa", None),  # a piece in the middle of a word cuts the word (fix round r1, F2)
        ("ab-ca-b", "ca", (3, 5)),
    ],
)
def test_g2_exactly_one_place(message: str, candidate: str, expected: tuple[int, int] | None) -> None:
    assert g(message, candidate) == expected


# ---- G3: every short message over the character classes against a brute-force oracle ---------------------------------

CLASSES = ("a", "A", "ß", "s", "S", LIGATURE, "i", "̇", "̈", " ", " ", "\t")
LONGEST = 5  # every shorter message, and every `STEP`-th of this length
STEP = 7  # no factor of 12: every class stands at every place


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


# ---- G4 --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "candidate"),
    [
        ("Zahnarzt", ""),
        ("", "Zahnarzt"),
        ("Zahn", "Zahnarzt"),  # longer than the message
        ("̈̈", "a"),  # a message of combining marks only
    ],
)
def test_g4_degenerate_inputs_find_nothing(message: str, candidate: str) -> None:
    assert g(message, candidate) is None


# ---- G5 --------------------------------------------------------------------------------------------------------------


Pair = tuple[tuple[int, int] | None, tuple[int, int] | None]


def pair(message: str, when: str | None, text: str | None) -> Pair:
    return ground_pair(_View(message), when, text)


@pytest.mark.parametrize(
    ("message", "when", "text", "expected"),
    [
        ("(ab)(cd)", "(ab)", "(cd)", ((0, 4), (4, 8))),  # adjacent: nothing shared
        ("abcdef", "abcdef", "cd", ((0, 6), None)),  # one inside the other
        ("abcdef", "cd", "abcdef", (None, (0, 6))),
        ("aa bb cc", "aa bb", "bb cc", (None, None)),
    ],
)
def test_g5_the_two_spans_may_not_overlap(message: str, when: str | None, text: str | None, expected: Pair) -> None:
    assert pair(message, when, text) == expected


# ---- a piece that cuts a word ----------------------------------------------------------------------------------------

SENTENCE = "Erinnere mich morgen um 15 Uhr an den Zahnarzt"


F2_CUT = [
    ("Erinnere mich heute um 18h30 an den Zahnarzt", "heute um 18"),  # ends before a digit
    ("Erinnere mich morgen an den Zahnarzt", "den Zahnar"),  # ends before a letter
    ("Erinnere mich morgen an den Zahnarzt", "rinnere mich"),  # starts after a letter
    ("Erinnere mich morgen um 15 Uhr", "5 Uhr"),  # starts after a digit
]


@pytest.mark.parametrize(("message", "candidate"), F2_CUT)
def test_fixr1_f2_a_span_that_cuts_a_word_is_not_grounded(message: str, candidate: str) -> None:
    assert candidate in message
    assert g(message, candidate) is None
    assert ground_pair(_View(message), candidate, "?")[0] is None


F2_WHOLE = [
    ("Erinnere mich (morgen um 15 Uhr). Danke", "morgen um 15 Uhr"),
    ("Erinnere mich morgen um 15.30 Uhr", "morgen um 15"),  # a full stop is no letter or digit
    ("morgen", "morgen"),
]


@pytest.mark.parametrize(("message", "candidate"), F2_WHOLE)
def test_fixr1_f2_a_span_between_non_word_characters_is_still_grounded(message: str, candidate: str) -> None:
    assert g(message, candidate) == span_of(message, candidate)


def test_fixr1_f2_the_cut_of_either_piece_refuses_the_pair() -> None:
    message = "Erinnere mich morgen um 15 Uhr an den Zahnarzt"
    view = _View(message)
    assert None not in ground_pair(view, "morgen um 15 Uhr", "den Zahnarzt")
    assert ground_pair(view, "morgen um 15 Uhr", "den Zahnar")[1] is None
    assert ground_pair(view, "orgen um 15 Uhr", "den Zahnarzt")[0] is None


# ---- G9 --------------------------------------------------------------------------------------------------------------

AT = datetime(2027, 1, 16, 15, 0, tzinfo=TZ)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Zahnarzt!!", "Zahnarzt!"),
        (" Zahnarzt. ", "Zahnarzt."),  # the end mark is taken before the white space is stripped
        ("Zahnarzt?", "Zahnarzt?"),  # only `.` and `!` are end marks
    ],
)
def test_g9_proposal_of_cuts_one_end_mark(text: str, expected: str) -> None:
    assert proposal_of(AT, text) == Proposal(AT, expected)


@pytest.mark.parametrize(
    "text",
    [
        "",
        ".",
        "Zahn​arzt",
    ],
)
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


# ---- G11: every code point through the view and the search -----------------------------------------------------------

CHUNK = 0x40000
CHUNKS = [(lo, min(lo + CHUNK, 0x110000)) for lo in range(0, 0x110000, CHUNK)]


def kind(c: str) -> tuple[str, int, bool, bool]:
    """What the code can tell about a character: two of the same kind side by side take the same way."""
    changes = unicodedata.normalize("NFKD", c) != c or norm(c) != c
    return unicodedata.category(c), unicodedata.combining(c), changes, c.isspace()


def worth_a_message(lo: int, hi: int) -> list[str]:
    """Everything below U+0250 (the Latin letters, digits and signs people here type), every character that changes in
    the normal form, every mark, both ends of each stretch of one kind, and every 64th of the rest.

    Left out are only characters from U+0250 on inside a stretch of one kind: mostly ideographs, private use and code
    points nobody has assigned, but also letters and signs of other scripts."""
    chars = [chr(cp) for cp in range(lo, hi) if cp not in SURROGATES]
    kinds = [None, *map(kind, chars), None]
    return [
        c
        for n, (c, before, here, after) in enumerate(zip(chars, kinds, kinds[1:], kinds[2:], strict=False))
        if here is not None
        and (c < "\u0250" or here[2] or here[0][0] in "MZ" or before != here or after != here or n % 64 == 0)
    ]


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
    for c in worth_a_message(lo, hi):
        for message in ("a" + c + "b", "x " + c + " y"):
            count += 1
            view = _View(message)
            check_view(message, view)
            for cand in {message, *message, "ab"}:
                check_ground(message, view, cand)
    elapsed = time.thread_time() - started
    print(f"G11 {lo:05X}-{hi:05X}: {count} messages, {elapsed:.1f} s")
    assert elapsed < LIMIT_SECONDS


# ---- G14: the span rule at its borders -------------------------------------------------------------------------------


def ss(message: str, literal: str) -> bool:
    i = message.find(literal)
    assert i >= 0
    return span_short(message, i, i + len(literal))


def test_g14_a_day_word_at_the_far_end_does_not_wrap_around() -> None:
    assert ss("Morgen um 15 Uhr erinnere mich an die Sitzung am Samstag", "Morgen um 15 Uhr") is False  # (a)


@pytest.mark.parametrize("literal", ["15 Uh", "5 Uhr", "m 15"])
def test_g14_a_span_inside_a_word_takes_the_word_whole(literal: str) -> None:
    assert ss("Erinnere mich morgen um 15 Uhr an X", literal) is True  # (d)


def test_g14_a_span_inside_a_word_never_counts_that_word_as_a_neighbour() -> None:
    assert ss("Erinnere mich Montagmorgen an X", "morgen") is False  # the touched word is the span itself
    assert ss("Erinnere mich morgen Zahnarzt an X", "arz") is True  # `morgen` is left of the word `Zahnarzt`


def is_word_oracle(c: str) -> bool:
    return unicodedata.category(c)[0] in "LMN"


@pytest.mark.parametrize(("lo", "hi"), CHUNKS, ids=[f"{lo:05X}" for lo, _ in CHUNKS])
def test_g14_g_the_word_rule_and_every_separator(lo: int, hi: int) -> None:
    started = time.thread_time()
    head, tail = "Erinnere mich an den Zahnarzt morgen", "um 15 Uhr"
    separators = 0
    wrong = [cp for cp in range(lo, hi) if brain._is_word_char(chr(cp)) != is_word_oracle(chr(cp))]
    assert wrong == []
    for c in worth_a_message(lo, hi):
        if not is_word_oracle(c):
            separators += 1
            message = head + c + tail
            assert span_short(message, len(head) + 1, len(message)) is True, hex(ord(c))
    elapsed = time.thread_time() - started
    print(f"G14g {lo:05X}-{hi:05X}: {separators} separators, {elapsed:.1f} s")
    assert elapsed < LIMIT_SECONDS


# ---- G16: the span rule against the real parser ----------------------------------------------------------------------


def cases_of(position: str, now: datetime) -> tuple[Counter[str], list[str], list[str]]:
    counts: Counter[str] = Counter()
    unsafe: list[str] = []
    wrong_on_full: list[str] = []
    for phrase in full_phrases(now):
        want = reads(phrase, now)
        for n, (text, words) in enumerate(spaced_variants(phrase)):
            gaps = text != phrase
            sep = "plain"
            if gaps:
                sep = next((s for s in SEPARATORS if s in text), "?")
            spans = None
            # behind the plain phrase every mark, behind each variant of the spaces one of them in turn
            for punct in (PUNCTUATION[n % len(PUNCTUATION)],) if gaps else PUNCTUATION:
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


@pytest.mark.parametrize(("position", "now"), list(zip(POSITIONS, NOWS * 2, strict=False)))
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
    """`span_short` does not see a day word farther than `TIME_NEAR` words away; `day_elsewhere` does (R-1d2-17)."""
    message, literal = KNOWN_GAP
    assert ss(message, literal) is False
    assert ss(message.replace("gegen kurz vor Ende", "gegen Ende"), literal) is True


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


# ---- fix round r3: pins for the gaps the mutation sweep found --------------------------------------------------------
