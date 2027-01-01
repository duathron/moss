"""Part V1a, rows W19, L9, T16, T17 (and T8/T8b as far as the vocabulary decides): `moss.words` and its list files.

A failing test names a file, never a line or a word of a list (plan D4): the CI log is public. So nothing here compares
or prints list content in an assertion; words that stand in this file are examples from the plan.
"""

import hashlib
import importlib.util
import inspect
import re
import shutil
import stat
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from types import ModuleType

import pytest
from leak_world import Repo
from test_leakcheck_git import LEAKCHECK, git_out

from moss import leakcheck, privacy, words

ROOT = Path(__file__).resolve().parent.parent
FOLDER = "src/moss/wordlists/"
LISTS = ROOT / FOLDER
# Plan D2: the file `words` of enz/german-wordlist, commit 1071d87d9535b57b80ec076c699f2578a28ee9dc.
ENZ_SHA256 = "20095928ca70974fb5d86e44f10181cee16e2831b0d4b1a4ddd12c261aebc5e9"
ENZ_COUNT = 685_829
CC0_SHA256 = "a2010f343487d3f7618affe54f789f5487602331c0a8d03f49e9a7c547cf0499"
PARTS = [f"words-{n}.txt" for n in range(1, 10)]
OWN = ["cities.txt", "extra.txt", "removed.txt", "surnames.txt"]
HEALTH = ("gesundheit.txt", "gesundheit-paare.txt")
NAMES = sorted([*PARTS, *OWN, "cc0.txt", *HEALTH])  # the health lists belong to `moss.privacy`
# Plan D7, written out a second time on purpose.
OPEN_RARE = 63  # see test_a_surname_that_is_a_rare_word_is_removed
ENDINGS = ("s", "es", "'s", "’s", "'", "’", "n", "en", "ens")


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("wordlist_candidates", ROOT / "scripts" / "wordlist_candidates.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def lines(name: str) -> list[str]:
    return (LISTS / name).read_text(encoding="utf-8").splitlines()


# ---------------------------------------------------------------- the files


def test_the_nine_parts_are_the_unchanged_list() -> None:
    data = b"".join((LISTS / name).read_bytes() for name in PARTS)
    assert hashlib.sha256(data).hexdigest() == ENZ_SHA256
    assert data.count(b"\n") == ENZ_COUNT
    assert max((LISTS / name).stat().st_size for name in PARTS) <= 1_000_000
    assert hashlib.sha256(data[:-1]).hexdigest() != ENZ_SHA256  # null control


def test_the_licence_text_is_the_one_of_the_source() -> None:
    assert hashlib.sha256((LISTS / "cc0.txt").read_bytes()).hexdigest() == CC0_SHA256


def not_plain(folder: Path) -> list[str]:
    """Names of entries that are not regular `.txt` files. The image rule opens nothing else."""
    return sorted(p.name for p in folder.iterdir() if not stat.S_ISREG(p.lstat().st_mode) or p.suffix != ".txt")


def test_the_folder_holds_exactly_the_list_files_and_only_regular_ones() -> None:
    assert stat.S_ISDIR(LISTS.lstat().st_mode)
    assert sorted(p.name for p in LISTS.iterdir()) == NAMES
    assert not_plain(LISTS) == []


def test_null_control_a_link_a_folder_and_another_type_are_found(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a\n")
    (tmp_path / "link.txt").symlink_to("a.txt")
    (tmp_path / "sub.txt").mkdir()
    (tmp_path / "note.md").write_text("a\n")
    assert not_plain(tmp_path) == ["link.txt", "note.md", "sub.txt"]


@pytest.mark.parametrize("name", OWN)
def test_own_lists_are_clean_text(name: str) -> None:
    data = (LISTS / name).read_bytes()
    text = data.decode("utf-8")
    assert data.endswith(b"\n") and b"\r" not in data and b"\n\n" not in data, name
    assert clean(text.splitlines()) == (0, True), name


def clean(entries: list[str]) -> tuple[int, bool]:
    """How many lines hold anything but words, and whether they are sorted. "^" or "+" may stand before a form, never
    before the name itself: such a name would block nothing."""
    split = [line.split(" ") for line in entries]
    odd = sum(
        not all(map(str.isalpha, [name, *(f.removeprefix("^").removeprefix("+") for f in forms)]))
        for name, *forms in split
    )
    keys = [words._fold(name) for name, *_ in split]
    return odd, sorted(keys) == keys


def test_null_control_a_mark_before_a_name_is_found_also_after_sorting() -> None:
    marked = [f"^{line}" if line.startswith("Laura") else line for line in lines("removed.txt")]
    assert clean(marked)[0] == 1
    assert clean(sorted(marked, key=lambda line: words._fold(line.split(" ")[0]))) == (1, True)
    assert clean(["Groß groß ^Groß"]) == (0, True)


# ---------------------------------------------------------------- the leak check exemption (L9)


def unlisted_now(folder: Path) -> list[str]:
    return sorted(
        p.name for p in folder.iterdir() if hashlib.sha256(p.read_bytes()).hexdigest() not in leakcheck.PUBLIC_BLOBS
    )


def unlisted_ever() -> list[str]:
    """Paths under the list folder with a version, reachable from HEAD, whose hash is not in `PUBLIC_BLOBS`."""
    shallow = git_out("no git, or not a git repository", "rev-parse", "--is-shallow-repository")
    assert shallow == b"false\n", "the history is shallow, fetch all of it"
    options = "--diff-merges=separate --root --raw --no-renames --no-abbrev -z --format=".split()
    log = git_out("git log failed", "-c", "log.follow=false", "log", *options, "HEAD", "--", FOLDER)
    paths = {(oid, path) for _, oid, path in leakcheck._raw_entries(log)}
    bad: set[str] = set()
    with leakcheck._Objects() as objects:
        for oid, path in paths:
            kind, data = objects.get(oid)
            if kind != b"blob" or data is None or hashlib.sha256(data).hexdigest() not in leakcheck.PUBLIC_BLOBS:
                bad.add(path)
    return sorted(bad)


def test_every_list_file_is_exempt_from_the_leak_check() -> None:
    assert unlisted_now(LISTS) == []


def test_every_version_in_the_history_is_exempt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    assert unlisted_ever() == []


def test_null_control_a_missing_hash_names_only_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = Repo(tmp_path)
    old, new = "Apfel\n", "Apfel\nZaun\n"
    repo.commit({FOLDER + "a.txt": old, FOLDER + "b.txt": "Birne\n", "other.txt": "x\n"})
    repo.commit({FOLDER + "a.txt": new})
    monkeypatch.chdir(repo.root)
    for name, value in repo.env.items():
        monkeypatch.setenv(name, value)
    listed = [hashlib.sha256(t.encode()).hexdigest() for t in (old, new, "Birne\n")]
    monkeypatch.setattr(leakcheck, "PUBLIC_BLOBS", tuple(listed))
    assert (unlisted_ever(), unlisted_now(repo.root / FOLDER)) == ([], [])
    monkeypatch.setattr(leakcheck, "PUBLIC_BLOBS", tuple(listed[1:]))  # the old version is only in the history
    assert (unlisted_ever(), unlisted_now(repo.root / FOLDER)) == ([FOLDER + "a.txt"], [])
    monkeypatch.setattr(leakcheck, "PUBLIC_BLOBS", tuple(listed[:2]))
    assert (unlisted_ever(), unlisted_now(repo.root / FOLDER)) == ([FOLDER + "b.txt"], ["b.txt"])


def test_the_guard_reads_the_leakcheck_that_runs() -> None:
    assert Path(leakcheck.__file__).resolve() == ROOT / LEAKCHECK


# ---------------------------------------------------------------- loading (T16)


@pytest.fixture
def copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A copy of the list folder that `words` reads instead of the real one."""
    folder = tmp_path / "wordlists"
    shutil.copytree(LISTS, folder)
    monkeypatch.setattr(words, "_DIR", folder)
    words._load.cache_clear()
    yield folder
    words._load.cache_clear()


def test_unchanged_lists_load(copy: Path) -> None:
    assert len(words.load().known) >= ENZ_COUNT


def flip(path: Path) -> None:
    data = bytearray(path.read_bytes())
    data[0] ^= 1
    path.write_bytes(data)


def broken_utf8(path: Path) -> None:
    path.write_bytes(b"\xff" + path.read_bytes()[1:])


def gone(path: Path) -> None:
    path.rename(path.parent.parent / "elsewhere")


@pytest.mark.parametrize(
    ("name", "damage"),
    [*((name, flip) for name in [*PARTS, *OWN, *HEALTH]), (PARTS[0], broken_utf8), (PARTS[0], gone)],
)
def test_a_changed_or_missing_list_refuses(copy: Path, name: str, damage: Callable[[Path], None]) -> None:
    damage(copy / name)
    with pytest.raises(words.WordListError) as caught:
        words.is_known("Haus", False)
    assert str(caught.value) == f"word list unusable: {name}"
    with pytest.raises(words.WordListError):  # the refusal stays, also for the other question
        words.is_surname("Koch")


def test_two_parts_swapped_refuse(copy: Path) -> None:
    one, two = (copy / PARTS[0]).read_bytes(), (copy / PARTS[1]).read_bytes()
    (copy / PARTS[0]).write_bytes(two)
    (copy / PARTS[1]).write_bytes(one)
    with pytest.raises(words.WordListError):
        words.load()


def test_a_moved_boundary_between_two_parts_refuses(copy: Path) -> None:
    """The nine parts joined are unchanged, but the words at the cut would become fragments."""
    one, two = (copy / PARTS[0]).read_bytes(), (copy / PARTS[1]).read_bytes()
    (copy / PARTS[0]).write_bytes(one[:-4])
    (copy / PARTS[1]).write_bytes(one[-4:] + two)
    with pytest.raises(words.WordListError):
        words.load()


def test_a_repaired_list_loads_after_a_failure(copy: Path) -> None:
    good = (copy / "extra.txt").read_bytes()
    flip(copy / "extra.txt")
    with pytest.raises(words.WordListError):
        words.load()
    (copy / "extra.txt").write_bytes(good)
    assert words.is_known("Haus", False)


def test_two_threads_at_the_first_call_load_once(copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[str] = []
    real, together = words._read, threading.Barrier(4)

    def read(name: str) -> bytes:
        reads.append(name)
        return real(name)

    def call() -> None:
        together.wait(10)
        found.append(words.load())

    found: list[words.Vocabulary] = []
    monkeypatch.setattr(words, "_read", read)
    threads = [threading.Thread(target=call, daemon=True) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert sorted(reads) == sorted([*PARTS, *OWN, *HEALTH])
    assert len(found) == 4 and len({id(vocabulary) for vocabulary in found}) == 1


def test_the_lists_are_read_on_first_use_and_once() -> None:
    code = (
        "from moss import words\n"
        "assert words._load.cache_info().misses == 0\n"
        "words.is_known('Haus', False), words.is_known('Haus', True), words.is_surname('Koch')\n"
        "assert words._load.cache_info().misses == 1\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=25, check=False)  # noqa: S603
    assert (done.returncode, done.stderr) == (0, b"")


# ---------------------------------------------------------------- is_known (D6, T8, T8b, T17)


def test_the_interface_v1b_calls() -> None:
    known = inspect.signature(words.is_known)
    assert str(known) == "(word: str, sentence_start: bool) -> bool"  # no way to hand in another vocabulary (W20)
    assert str(inspect.signature(words.is_surname)) == "(word: str) -> bool"


@pytest.mark.parametrize(
    "word",
    # T17 and D3: names, cities, their endings, small and capital; T8; words that are in no list at all
    "Meier Meiers meier Laura laura Till till Kiels "
    "Hamm hamm Müller Mika Xqzt Rose Weber "
    "Lidl "
    # mainly a name, also small or with an ending; made from a removed name
    "malte Beringen Schmitzen Kluges Lenzes "
    "Kölner Kölnerin kölnischer "
    "Fritzchen Röschen Jenenser Kölsch hallesche "
    "hällisch Gießen "
    # pet forms of first names that are also rare words
    "Kalli kalli Moly".split(),
)
def test_names_cities_and_unknown_words_are_unknown_everywhere(word: str) -> None:
    assert [words.is_known(word, start) for start in (False, True)] == [False, False]


@pytest.mark.parametrize(
    "word",
    # T17, T8b, D3 "function word", D5 "stays"; forms of removed names that are plain words
    "frank rosa Kuchen TÜV whatsapp weiß Berliner Toniebox Mo".split(),
)
def test_plain_words_are_known_everywhere(word: str) -> None:
    assert [words.is_known(word, start) for start in (False, True)] == [True, True]


@pytest.mark.parametrize("word", ["Groß", "Davor", "Und", "Kommt", "Tüv", "Warmes"])
def test_a_capital_that_only_a_sentence_start_explains(word: str) -> None:
    assert (words.is_known(word, True), words.is_known(word, False)) == (True, False)


def test_only_the_mark_opens_a_removed_name_at_the_start_of_a_sentence() -> None:
    """Null control for "^Groß": other names whose small form is a word stay unknown there."""
    assert [word for word in "Frank Rosa Ernst Reiner Matt".split() if words.is_known(word, True)] == []


def test_a_small_word_may_be_a_noun_but_a_capital_in_a_sentence_must_be_in_the_list() -> None:
    assert words.is_known("haus", False) and words.is_known("Haus", False)
    assert words.is_known("gehen", False) and words.is_known("Gehen", False)
    assert words.is_known("warmes", False) and not words.is_known("Warmes", False)


@pytest.mark.parametrize(
    "word", ["", " ", "\n", "Haus\n", " Haus", "Haus Garten", "HAUS", "hAus", "15", "Haus-Tür", "-"]
)
def test_what_is_not_one_word_is_unknown(word: str) -> None:
    assert [words.is_known(word, start) for start in (False, True)] == [False, False]


@pytest.mark.parametrize("word", ["Papiertonnenfest", "Kuchenlaura", "Gartenbremen"])
def test_compounds_are_not_taken_apart(word: str) -> None:
    assert not words.is_known(word, True)


def test_a_loose_accent_is_the_same_letter() -> None:
    assert words.is_known("Ta\u0308tigkeit", False) and words.is_known("Tätigkeit", False)
    assert not words.is_known("Mu\u0308ller", False)


def removed() -> dict[str, list[str]]:
    entries = [line.split(" ") for name in ("removed.txt", "cities.txt") for line in lines(name)]
    return {name: [form.removeprefix("^").removeprefix("+") for form in kept] for name, *kept in entries}


def spellings(name: str) -> set[str]:
    forms = {name, *(name + ending for ending in ENDINGS)}
    forms |= {form.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})) for form in forms}
    return forms | {form.lower() for form in forms}


def test_a_removed_name_blocks_every_form() -> None:
    """Row W19. Only the forms written behind the name in its own line stay."""
    entries = removed()
    kept = {form for forms in entries.values() for form in forms}
    wrong = sum(
        words.is_known(form, start) for name in entries for form in spellings(name) - kept for start in (False, True)
    )
    assert wrong == 0, "removed.txt or cities.txt"


def test_null_control_without_the_endings_forms_get_through(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(words, "_ENDINGS", ())
    assert words.is_known("Hubers", False) and words.is_known("Kiels", False)
    assert not words.is_known("Huber", False)


def test_a_kept_form_belongs_to_its_name_and_is_known() -> None:
    entries = removed()
    foreign = sum(words._fold(name) not in words.name_stems(form) for name, forms in entries.items() for form in forms)
    useless = sum(not words.is_known(form, True) for forms in entries.values() for form in forms)
    same = sum(name in forms for name, forms in entries.items())
    assert (foreign, useless, same) == (0, 0, 0), "removed.txt or cities.txt"


def test_words_made_from_a_removed_name_are_removed_too() -> None:
    """The numbers count ordinary words that only look like one ("Hammer", "Berliner", "Söhnchen"), all read by hand.
    Another number means: look at the difference with `words._fold` and decide for each word."""
    by_fold: dict[str, list[str]] = {}
    for word in words.load().known:
        by_fold.setdefault(words._fold(word), []).append(word)

    def left(name: str, endings: str) -> int:
        names = [words._fold(line.split(" ")[0]) for line in lines(name)]
        made = {word for key in names for ending in endings.split() for word in by_fold.get(key + ending, ())}
        return sum(words.is_known(word, True) for word in made)

    assert (left("cities.txt", "er ers ern erin erinnen isch"), left("removed.txt", "chen lein")) == (10, 37)


def test_city_adjectives_are_removed_with_every_ending() -> None:
    """All forms on -isch, -sch, -erisch. The number counts other words that only look like one ("jenisch",
    "bündisch", "Bonschen"), read by hand."""
    names = {words._fold(line.split(" ")[0]) for line in lines("cities.txt")}
    stems = {name for name in names if re.search(r"(?:i|[bln])sch$", name)}
    for name in names:
        for core in {name, *(name.removesuffix(end) for end in ("en", "er", "e", "a", "n"))}:
            stems |= {core + end for end in ("isch", "sch", "erisch")}
    endings = {step + end for step in ("", "er", "st", "est") for end in ("", "e", "em", "en", "er", "es", "s")}
    forms = {stem + ending for stem in stems for ending in endings}
    left = {word for word in words.load().known if words._fold(word) in forms and words.is_known(word, True)}
    assert len(left) == 24


def test_pet_forms_of_removed_names_are_removed_too() -> None:
    """Short words on -i, -y, -ie whose stem begins a removed name. The number counts the everyday words among them
    ("Pulli", "Teddy", "Mami"), read by hand. Another number means: decide for each word that is new."""
    names = {words._fold(name) for name in removed()}
    starts = {name[:length] for name in names for length in range(3, len(name))}
    left = 0
    for word in words.load().known:
        stem = re.sub(r"(?:ie|i|y)$", "", words._fold(word))
        if len(word) <= 7 and stem != words._fold(word) and {stem, re.sub(r"(.)\1$", r"\1", stem)} & starts:
            left += words.is_known(word, True)
    assert left == 167


def test_a_surname_that_is_a_rare_word_is_removed() -> None:
    """A surname that hardly any compound of the list is made with is no everyday word, so it is unknown.

    The number counts what a review by hand left open ("Ehemann" and "Feldweg" are everyday). Another number
    means: `scripts/wordlist_candidates.py` explains the rule, decide for each word that is new."""
    script = load_script()
    by_fold = script.spellings(words.load())
    names = {words._fold(line.split(" ")[0]) for line in lines("surnames.txt")}
    names = {name for name in names if len(name) >= 3 and name in by_fold}
    count = script.compounds(names, by_fold)
    known = {name for name in names if any(words.is_known(word, False) for word in by_fold[name] if word[0].isupper())}
    assert len({name for name in known if count[name] < script.RARE}) == OPEN_RARE
    assert all(count[words._fold(word)] >= script.RARE for word in "Bach Koch Keller Berg Sommer".split())


@pytest.mark.parametrize("word", "Flake Neubauer Calypso".split())
def test_a_rare_word_that_is_a_name_is_unknown(word: str) -> None:
    for form in (word, word.lower(), word + "s"):
        assert [words.is_known(form, start) for start in (False, True)] == [False, False]


def test_a_small_word_whose_noun_is_a_name_is_marked() -> None:
    assert [word for word in ("jünger", "oberste", "barbieren") if not words.is_name_form(word)] == []
    assert [word for word in ("Jünger", "jüngeren", "spitzer", "koch", "") if words.is_name_form(word)] == []
    marked = [form[1:] for forms in words.load().removed.values() for form in forms if form.startswith("+")]
    assert len(marked) == 25
    for word in marked:
        assert word.islower()
        assert (words.is_known(word, False), words.is_known(word.capitalize(), False)) == (True, False)


def test_everyday_words_that_look_like_a_name_stay_known() -> None:
    everyday = """Keller Berg Zimmer Garten Hammer Kiefer Pfeffer Schnecken Krücken Feldweg Ehemann Stiefvater Reha
    Kamille Minze Euros Zehe Hefter Willkommen Bienen Lappen Kragen jünger spitzer fehlen klauen
    Mangold Spitzer Bacon Kalbfleisch Rauchfleisch Schlachter Locher Loop Merino Glaser Zimmerer Harzer Schwarzwälder
    Amaryllis Weiher Bauhaus Scout Sittich Mokka Kufen Eichhorn""".split()
    assert [word for word in everyday if not words.is_known(word, False)] == []


def test_no_letter_opens_a_removed_name_by_its_other_case() -> None:
    """Every code point whose upper or lower case is the first letter of a removed name, for example dotless i."""
    first: dict[str, list[str]] = {}
    for name in removed():
        first.setdefault(name[0], []).append(name)
    kept = {form for forms in removed().values() for form in forms}
    tried, wrong = set(), 0
    for letter in map(chr, range(sys.maxunicode + 1)):
        for other in {letter.upper(), letter.lower(), letter.title(), letter.casefold()} & {*first}:
            for word in (letter + name[1:] for name in first[other]):
                tried.add(letter)
                wrong += word not in kept and (words.is_known(word, False) or words.is_known(word, True))
    assert "ı" in tried and "i" in tried
    assert wrong == 0


def test_no_word_is_known_through_another_letter() -> None:
    """The other case of a word must have the same folded form, because the removal check saw only that."""
    odd = [c for c in map(chr, range(sys.maxunicode + 1)) if words._fold(c.upper()) != words._fold(c)]
    assert "ı" in odd
    known = {word[1:] for word in words.load().known if word[0] == "I"}
    assert sum(words.is_known(c + rest, True) for c in odd if c.upper() == "I" for rest in known) == 0


def test_a_name_stands_once_in_the_two_removal_files() -> None:
    keys = [words._fold(line.split(" ")[0]) for name in ("removed.txt", "cities.txt") for line in lines(name)]
    assert len(set(keys)) == len(keys), "removed.txt or cities.txt"


def test_the_supplement_is_short_and_adds_only_what_is_missing() -> None:
    extra = lines("extra.txt")
    base = {word for name in PARTS for word in lines(name)}
    assert len(extra) <= 900, "extra.txt"
    assert sum(word in base for word in extra) == 0, "extra.txt"
    assert sum(not words.is_known(word, False) for word in extra) == 0, "extra.txt"  # none is a removed name


# ---------------------------------------------------------------- the supplement and the filter (W8-6)


def listed(art: str, name: str, *nicknames: str) -> privacy.Name:
    return privacy.Name(art=art, name=name, spitznamen=nicknames, rolle="", geburtsdatum=None)


def sent(text: str, *names: tuple[str, ...]) -> str:
    """The text as it leaves for Claude, beside a family that lists these (kind, name, nicknames)."""
    family = [listed(*name) for name in names]
    piece = privacy.Piece(text=text, private=False, health=False, creator=1)
    day = date(2026, 12, 26)
    got = privacy.outgoing("verstehen", [piece], names=family, plain_words=(), asked_by=1, today=day, birthday=None)
    return got.texts[0] if isinstance(got, privacy.Filtered) else ""


def in_the_clear(pairs: list[tuple[str, str]]) -> int:
    """How many of the (name, word) leave with the word readable, although the family has listed the name."""
    return sum(word in sent(f"wir brauchen {word} bis Freitag", ("tier", name)) for name, word in pairs)


def fronts() -> list[tuple[str, str]]:
    """Each supplement word with every front of it that a family may have listed: the rest is a word."""
    return [
        (word[:cut], word)
        for word in lines("extra.txt")
        for cut in range(3, len(word) - 2)
        if words.is_in_supplement(word)  # not "Mitbringen": "mitbringen" is a word of the big list
        if words.is_known(word[cut:], True) and words.is_known(word[:cut], True)
    ]


def test_a_listed_name_is_hidden_also_if_it_is_or_begins_a_supplement_word() -> None:
    whole = [(word, word) for word in lines("extra.txt") if len(word) > 2]
    assert len(whole) > 700 and len(fronts()) > 500
    assert in_the_clear(whole) == 0, "extra.txt"
    assert in_the_clear(fronts()) == 0, "extra.txt"


def test_a_listed_name_is_hidden_also_in_the_middle_and_at_the_end() -> None:
    """Every word of five letters and more, wherever it stands; a shorter one between words."""
    inside = [
        (word[start:end].capitalize(), word)
        for word in lines("extra.txt")
        if words.is_in_supplement(word)
        for start in range(3, len(word) - 2)
        for end in range(start + 3, len(word) + 1)
        if words.is_known(word[start:end].capitalize(), False)
        if end - start > 4
        or (
            words.is_known(word[:start], False) and (end == len(word) or words.is_known(word[end:].capitalize(), False))
        )
    ]
    assert len(inside) > 1000
    assert sum(not privacy.tells_a_name(word, privacy._Index([listed("tier", name)])) for name, word in inside) == 0
    assert sent("Picknickkorb packen", ("tier", "Korb")) == "UNBEKANNT_1 packen"
    for name in (("person", "Laterne"), ("person", "Mika", "Laterne")):
        assert "laterne" not in sent("Laternenbasteln am Freitag", name).lower()


def test_a_short_name_that_stands_in_a_word_only_by_chance_hides_nothing() -> None:
    for name, word in (("Ben", "Grillabend"), ("Lars", "Klarspüler"), ("Tom", "Bankautomat"), ("Oma", "Tomaten")):
        assert sent(f"{word} am Freitag", ("person", name)) == f"{word} am Freitag", word


def test_forgetting_finds_a_name_typed_in_front_of_a_word_that_begins_like_it() -> None:
    texts = ["Benhausaufgabenheft", "Theatheaterprobe", "Matsmatschhose", "Grillabend"]
    names = [listed("person", name) for name in ("Ben", "Thea", "Mats")]
    assert privacy.mentions(texts, names) == [True, True, True, False]


def test_null_control_without_the_rule_a_front_gets_through(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privacy, "tells_a_name", lambda word, index: False)
    missed = in_the_clear(fronts())
    assert missed > 500


def test_a_second_listed_name_behind_the_first_is_hidden_too() -> None:
    mika, cat = ("person", "Mika"), ("tier", "Laterne")
    assert sent("Mikalaternenbasteln am Freitag", mika) == "PERSON_1-laternenbasteln am Freitag"
    assert "laterne" not in sent("Mikalaternenbasteln am Freitag", mika, cat)
    assert sent("Laternenbasteln am Freitag", mika, cat) == "TIER_1-basteln am Freitag"


def test_a_place_listed_only_as_what_it_is_hides_no_supplement_word() -> None:
    about = [word for word in lines("extra.txt") if word.startswith("Kita")]
    assert len(about) > 15
    assert [word for word in about if sent(f"das {word} planen", ("einrichtung", "Kita")) != f"das {word} planen"] == []
    whole = ("einrichtung", "Kita Sonnenschein")
    assert sent("Kitafest am Freitag", whole) == "Kitafest am Freitag"
    for text in ("Kita Sonnenschein", "Sonnenschein", "Sonnenscheins", "Sonnenscheinkitafest", "Sonnenscheinbasar"):
        assert "sonnenschein" not in sent(f"{text} am Freitag", whole).lower(), text
    assert "laterne" not in sent("Laternenbasteln", ("einrichtung", "Kita Laterne")).lower()


def test_supplement_words_hold_no_usual_name() -> None:
    """The numbers count words read by hand: a front that is on a list of names but means the thing ("Elternbrief",
    "Kinderturnen"), and a pet name that is only the thing or chance ("Ladesäule", "Wichtelgeschenk").
    Another number means: decide for each word that is new, in doubt it stays out."""
    pets = """Keks Motte Krümel Pusteblume Maus Hase Bär Schnecke Käfer Flocke Biene Schatz Spatz Zwerg Wichtel Wolke
    Stern Sonne Mond Kugel Socke Pünktchen Muffin Cookie Zimt Kiwi Mango Bohne Erbse Pudding Simba Luna Balu Rocky Bella
    Minka Felix Tiger Schnuppe Waffel Nudel Schoko Brezel Floh Struppi Murmel Hexe Prinz Engel Frosch Fuchs Igel Eule
    Mucki Purzel Räuber Drache Löwe Panda Kater Honig Knirps Perle Rosine Kürbis Kastanie""".split()
    extra = lines("extra.txt")
    named_first = {word for front, word in fronts() if words.is_listed(front)}
    named = {word for word in extra if any(words._fold(pet) in words._fold(word) for pet in pets)}
    assert (len(named_first), len(named)) == (77, 7), "extra.txt"


def test_ordinary_titles_are_readable_and_no_health_word_is() -> None:
    titles = """Theaterfest in der Kita am Freitag|Laternenbasteln am Montag um 16 Uhr|Bastelgeld mitgeben
    Elternbeitrag überweisen|Konzeptionstag, Kita zu|Bastelmaterial für das Sommerfest kaufen
    Handyvertrag kündigen bis Ende Januar|Reifenwechseltermin ausmachen|Geburtstagseinladungen schreiben
    Sperrmülltermin bestellen|Winterräder und Treppenschutz abholen|Babysitterin fragen
    Umzugskisten und Tupperdosen""".replace("\n    ", "|").split("|")
    assert [title for title in titles if sent(title) != title] == []
    assert sent("Theaterkrempel mitgeben") == "UNBEKANNT_1 mitgeben"  # null control
    # "Krankmeldung", "Zahnen" and five more stand there for longer: known, but such a text is never sent
    assert sum(privacy.is_health(word, ()) for word in lines("extra.txt")) == 7, "extra.txt"


# ---------------------------------------------------------------- is_surname (D5)


@pytest.mark.parametrize(
    "word",
    "Koch Kochs koch Kochs’ Koch's Koch’s Schwarzens Weiß Weiss "
    "Groß Gross Jaeger KOENIG Müller Vögel Voegel "
    "Vögels Lidl klein "
    # everyday words, but common names, trades or colours (gate round 2)
    "Grün grün Mai "
    "Rosen Morgen "
    "Lassen "
    # small, but rather a name or a place, or rare as a word (close gate)
    "heuer fuhr zimmern bauern".split(),
)
def test_surnames(word: str) -> None:
    assert words.is_surname(word)


@pytest.mark.parametrize(
    "word",
    ["Schwimmkurs", "", "Ko ch", "kochen", "Arzt", "Links", "morgens"],
)
def test_other_words_are_no_surnames(word: str) -> None:
    assert not words.is_surname(word)


def test_weekdays_are_never_surnames() -> None:
    days = "Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag Sonnabend".split()
    forms = {form for day in days for form in spellings(day)} | set("Mo Di Mi Do Fr Sa So mo di mi do fr sa so".split())
    assert sorted(form for form in forms if words.is_surname(form)) == []


def test_every_surname_on_the_list_is_a_word_of_the_vocabulary() -> None:
    base = {words._fold(word) for name in PARTS for word in lines(name)}
    names = [words._fold(line.split(" ")[0]) for line in lines("surnames.txt")]
    assert sum(name not in base for name in names) == 1, "surnames.txt"  # "Lidl", asked for by the gate
    assert len(set(names)) == len(names), "surnames.txt"


def test_a_spelling_behind_a_surname_is_its_own_word() -> None:
    entries = [line.split(" ") for line in lines("surnames.txt")]
    odd = sum(
        words._fold(name) not in words.name_stems(form)
        or not words.is_known(form, True)
        or (form != form.lower() and words._fold(form) == words._fold(name))  # a capital is the surname itself
        for name, *forms in entries
        for form in forms
    )
    assert odd == 0, "surnames.txt"
