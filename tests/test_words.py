"""Part V1a, rows W19, L9, T16, T17 (and T8/T8b as far as the vocabulary decides): `moss.words` and its list files.

A failing test names a file, never a line or a word of a list (plan D4): the CI log is public. So nothing here compares
or prints list content in an assertion; words that stand in this file are examples from the plan.
"""

import hashlib
import inspect
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from leak_world import Repo
from test_leakcheck_git import LEAKCHECK, git_out

from moss import leakcheck, words

ROOT = Path(__file__).resolve().parent.parent
FOLDER = "src/moss/wordlists/"
LISTS = ROOT / FOLDER
# Plan D2: the file `words` of enz/german-wordlist, commit 1071d87d9535b57b80ec076c699f2578a28ee9dc.
ENZ_SHA256 = "20095928ca70974fb5d86e44f10181cee16e2831b0d4b1a4ddd12c261aebc5e9"
ENZ_COUNT = 685_829
CC0_SHA256 = "a2010f343487d3f7618affe54f789f5487602331c0a8d03f49e9a7c547cf0499"
PARTS = [f"words-{n}.txt" for n in range(1, 10)]
OWN = ["cities.txt", "extra.txt", "removed.txt", "surnames.txt"]
NAMES = sorted([*PARTS, *OWN, "cc0.txt"])
# Plan D7, written out a second time on purpose.
ENDINGS = ("s", "es", "'s", "’s", "'", "’", "n", "en", "ens")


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
    keys = [words._fold(line.split(" ")[0]) for line in lines(name)]
    odd = sum(not all(part.isalpha() for part in line.split(" ")) for line in lines(name))
    assert (odd, sorted(keys) == keys, text.isprintable()) == (0, True, False), name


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


def test_the_image_rule_lets_the_list_files_in() -> None:
    text = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert text.count(f"!{FOLDER}*.txt") == 1


# ---------------------------------------------------------------- loading (T16)


@pytest.fixture
def copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A copy of the list folder that `words` reads instead of the real one."""
    folder = tmp_path / "wordlists"
    shutil.copytree(LISTS, folder)
    monkeypatch.setattr(words, "_DIR", folder)
    words.load.cache_clear()
    yield folder
    words.load.cache_clear()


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


@pytest.mark.parametrize("name", [*PARTS, *OWN])
@pytest.mark.parametrize("damage", [flip, broken_utf8, gone])
def test_a_changed_or_missing_list_refuses(copy: Path, name: str, damage: Callable[[Path], None]) -> None:
    damage(copy / name)
    with pytest.raises(words.WordListError) as caught:
        words.is_known("Haus", False)
    # the parts have one common hash, so a changed part is reported as the whole list
    assert str(caught.value) in (f"word list unusable: {name}", "word list unusable: words-1.txt to words-9.txt")
    with pytest.raises(words.WordListError):  # the refusal stays, also for the other question
        words.is_surname("Koch")


def test_two_parts_swapped_refuse(copy: Path) -> None:
    one, two = (copy / PARTS[0]).read_bytes(), (copy / PARTS[1]).read_bytes()
    (copy / PARTS[0]).write_bytes(two)
    (copy / PARTS[1]).write_bytes(one)
    with pytest.raises(words.WordListError):
        words.load()


def test_the_lists_are_read_on_first_use_and_once() -> None:
    code = (
        "from moss import words\n"
        "assert words.load.cache_info().misses == 0\n"
        "words.is_known('Haus', False), words.is_known('Haus', True), words.is_surname('Koch')\n"
        "assert words.load.cache_info().misses == 1\n"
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
    "Meier Meiers meier Huber Laura laura Lauras Hans Moritz Erika Milan Milans Till Tim tim till Bremen Kiel Kiels "
    "Hamm hamm Frank Franks Rosa Rosas franks Müller Feldmann Gottfried Mkia Mika Xqzt Rose Jasmin Dan Weber "
    "Landaus Lauterbachs Mio".split(),
)
def test_names_cities_and_unknown_words_are_unknown_everywhere(word: str) -> None:
    assert [words.is_known(word, start) for start in (False, True)] == [False, False]


@pytest.mark.parametrize(
    "word",
    # T17, T8b, D3 "function word", D5 "stays"; forms of removed names that are plain words
    "frank rosa Essen essen Papiertonne papiertonne Koch Sommer Mai August nur Kuchen geburtstag TÜV tüv WhatsApp "
    "whatsapp dann Rosen Boden Kragen fuhr Benzin Rosenkohl Post Freitag Schwimmkurs im und raus weiß groß Jeans "
    "Montag Kleid Hafen Tierarzt".split(),
)
def test_plain_words_are_known_everywhere(word: str) -> None:
    assert [words.is_known(word, start) for start in (False, True)] == [True, True]


@pytest.mark.parametrize("word", ["Nur", "Davor", "Und", "Schnell", "Kommt", "Tüv", "Warmes"])
def test_a_capital_that_only_a_sentence_start_explains(word: str) -> None:
    assert (words.is_known(word, True), words.is_known(word, False)) == (True, False)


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
    return {name: kept for name, *kept in entries}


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
    foreign = sum(words._fold(name) not in words._stems(form) for name, forms in entries.items() for form in forms)
    useless = sum(not words.is_known(form, False) for forms in entries.values() for form in forms)
    same = sum(name in forms for name, forms in entries.items())
    assert (foreign, useless, same) == (0, 0, 0), "removed.txt or cities.txt"


def test_a_name_stands_once_in_the_two_removal_files() -> None:
    keys = [words._fold(line.split(" ")[0]) for name in ("removed.txt", "cities.txt") for line in lines(name)]
    assert len(set(keys)) == len(keys), "removed.txt or cities.txt"


def test_the_supplement_is_short_and_adds_only_what_is_missing() -> None:
    extra = lines("extra.txt")
    base = {word for name in PARTS for word in lines(name)}
    assert len(extra) <= 500, "extra.txt"
    assert sum(word in base for word in extra) == 0, "extra.txt"
    assert sum(not words.is_known(word, False) for word in extra) == 0, "extra.txt"  # none is a removed name


# ---------------------------------------------------------------- is_surname (D5)


@pytest.mark.parametrize(
    "word",
    "Koch Sommer Klein Wolf Berg Vogel Kochs koch Kochs’ Koch's Koch’s Sommers Winter Schwarz Schwarzens Weiß Weiss "
    "Groß Gross Jäger Jaeger König KOENIG Post Bauer Müller Huber Muster".split(),
)
def test_surnames(word: str) -> None:
    assert words.is_surname(word)


@pytest.mark.parametrize(
    "word", ["Schwimmkurs", "Geburtstag", "Kuchen", "Termin", "Turnen", "Schule", "Kita", "", "s", "Xqzt", "Ko ch"]
)
def test_other_words_are_no_surnames(word: str) -> None:
    assert not words.is_surname(word)


def test_weekdays_are_never_surnames() -> None:
    days = "Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag Sonnabend".split()
    forms = {form for day in days for form in spellings(day)} | set("Mo Di Mi Do Fr Sa So mo di mi do fr sa so".split())
    assert sorted(form for form in forms if words.is_surname(form)) == []


def test_every_surname_on_the_list_is_a_word_of_the_vocabulary() -> None:
    base = {words._fold(word) for name in PARTS for word in lines(name)}
    assert sum(words._fold(word) not in base for word in lines("surnames.txt")) == 0, "surnames.txt"
