"""Part W7-0: what the parents answer to a plan stays beside it. Also what `zeig`, `Vergiss` and `Was weißt du?` say
about answers, about steps that wait and about dates that have moved. Every answer of Claude is written by hand."""

import sqlite3
import time
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW
from memory_world import active, add, plan, step
from test_chat_plans_think import Chat, Fake, content, open_plans, started, stored
from test_chat_plans_think import claude as claude  # fixtures
from test_chat_plans_think import conn as conn
from test_chat_plans_think import say as say
from test_notify import OFF
from thinking_store import answer, family_store, link, tag
from thinking_world import question
from thinking_world import step as new_step

from moss import __main__ as main
from moss import chat_forms, chat_plans, keep, memory, only_own, store
from moss.keep import Moved
from moss.memory import SHARED
from moss.notify import Round
from moss.scheduler import TZ

TODAY = date(2027, 1, 15)
HALL = "Turnhalle"
KNOWN = "Was weißt du?"


def told(conn: sqlite3.Connection, number: int, viewer: Any = M1) -> list[tuple[str | None, str]]:
    return [(one.question, one.text) for one in keep.answers(conn, viewer).get(number, ())]


def finish(say: Chat, claude: Fake, *, me: int = M1, **more: Any) -> str:
    """`fertig`, and Claude has one step more and no question left, unless `more` says something else."""
    claude.answers.append(answer(new_step("Stühle leihen", "2027-02-03"), **({"fragen": []} | more)))
    return say("fertig", me=me)


def running(conn: sqlite3.Connection, title: str = "Turnfest", *answers: tuple[str | None, str], **more: Any) -> int:
    options = {name: more.pop(name) for name in ("by", "private") if name in more}
    number = active(conn, plan(title, **more), **options)
    if answers:
        assert memory.keep_answers(conn, options.get("by", M1), number, answers, NOW)
    return number


def calendar(conn: sqlite3.Connection, number: int = 1, member: int | None = None) -> None:
    conn.execute("INSERT INTO calendar VALUES (?, ?, ?, 5, NULL, NULL)", (number, f"kalender-{number}", member))


class Silent:
    """A channel that nothing is read from."""

    def send(self, msg: Any) -> None:
        pass


def unmark(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM app_meta WHERE key = 'scrub_due'")


def is_marked(conn: sqlite3.Connection) -> bool:
    """The file will be written anew, without what was deleted."""
    return conn.execute("SELECT 1 FROM app_meta WHERE key = 'scrub_due'").fetchone() is not None


def first_step(conn: sqlite3.Connection, number: int, viewer: int = M1) -> int:
    found = content(conn, number, viewer).steps[0].id
    assert found is not None
    return found


# ---- `fertig` stores them --------------------------------------------------------------------------------------------


def test_an_answer_stands_beside_the_plan_for_both(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    both = "Nach fertig lest ihr das beide."
    assert say(f"a: {HALL}").endswith(both) and both not in say(f"a: {HALL}")  # once is enough
    assert "Beantwortet" not in say(f"zeig {number}") and keep.answers(say.conn, M1) == {}
    assert f"\nBeantwortet:\n„Wo?“ {HALL}\n" in finish(say, claude)
    [new] = open_plans(say.conn)
    assert new != number and told(say.conn, number) == [] and told(say.conn, new) == [("Wo?", HALL)]
    say(f"ja {new}")
    for me in (M1, M2):
        assert f"\nBeantwortet:\n„Wo?“ {HALL}" in say(f"zeig {new}", me=me)


@pytest.mark.parametrize(
    ("asks", "line"), [(["Wo?"], f"„Wo?“ {HALL}"), (["Wo?", "Wie viele kommen?"], f"Dazu gesagt: {HALL}")]
)
def test_an_answer_without_a_letter(say: Chat, claude: Fake, asks: list[str], line: str) -> None:
    started(say, claude, fragen=[question(text) for text in asks])
    say(HALL)
    assert f"\nBeantwortet:\n{line}" in finish(say, claude)


def test_what_was_not_finished_is_not_stored(say: Chat, claude: Fake) -> None:
    started(say, claude)
    say("b: 8")
    say(f"a: {HALL}", delay=1)
    claude.answers.append("net")
    assert "habe ich noch" in say("fertig") and keep.answers(say.conn, M1) == {}
    say("zurück")
    finish(say, claude)
    assert told(say.conn, open_plans(say.conn)[0]) == [("Wie viele kommen?", "8")]  # it was still noted


def test_all_that_was_answered_is_stored(say: Chat, claude: Fake) -> None:
    number = running(say.conn, questions=("Wie viele Kinder kommen?", "Wie viele Kinder essen kein Fleisch?"))
    for text in ("a: 8", "b: 2 Kinder", ": 9 Kinder", ": sind jetzt 7 Kinder"):
        say(f"antwort {number}{text if text[0] == ':' else f' {text}'}")
    finish(say, claude, schritte=[])
    assert [text for _, text in told(say.conn, number)] == ["8", "2 Kinder", "9 Kinder", "sind jetzt 7 Kinder"]


def test_a_new_answer_to_the_same_question_takes_the_place(say: Chat, claude: Fake) -> None:
    started(say, claude)
    say("a: im Garten")
    finish(say, claude, fragen=[question("Wo?")])
    unmark(say.conn)
    [number] = open_plans(say.conn)
    memory.add_notes(say.conn, M1, number, [("Wo?", HALL)], NOW)  # moss itself does not ask the same once more
    finish(say, claude)
    assert told(say.conn, open_plans(say.conn)[0]) == [("Wo?", HALL)]
    assert is_marked(say.conn)  # the old words are still in the file


def test_answers_do_not_go_along_when_a_plan_is_shared(say: Chat, claude: Fake) -> None:
    claude.answers.append(answer(fragen=[question("Wo?")]))
    say("plane Theater für Papa heimlich am 20.2.")
    assert "lest ihr" not in say(f"a: {HALL}")
    finish(say, claude)
    [number] = open_plans(say.conn)
    assert told(say.conn, number) == [("Wo?", HALL)]
    reply = say(f"gemeinsam {number}")
    assert "Was du dazu geantwortet hast, war nur für dich: Ich habe es gestrichen." in reply
    [new] = open_plans(say.conn, M2)
    assert HALL not in say(f"zeig {new}", me=M2) and keep.answers(say.conn, M1) == {}


def test_only_the_newest_ten_are_shown(say: Chat) -> None:
    number = running(say.conn, "Turnfest", *[(None, f"Sache {n}") for n in range(12)], (None, "x" * 150))
    lines = say(f"zeig {number}").splitlines()
    at = lines.index("Beantwortet:")
    assert lines[at + 1] == "Dazu gesagt: Sache 3" and lines[at + 9 : at + 12] == [
        "Dazu gesagt: Sache 11",
        f"Dazu gesagt: {'x' * 99}…",
        "und 3 weitere",
    ]


# ---- who may know it -------------------------------------------------------------------------------------------------


def test_a_silent_claude_and_an_unknown_word_keep_the_answer_out_of_a_shared_plan(say: Chat, claude: Fake) -> None:
    number = running(say.conn, questions=("Wer geht mit?", "Wer kocht?"))
    say(f"antwort {number}: Eine Swarovskikette")
    reply = finish(say, claude, schritte=[])
    assert reply.endswith(
        "Sollt ihr sie beide lesen, schreib: antwort 8: Eine Swarovskikette"
    ) and "Dazu gesagt: Eine Swarovskikette (nur für dich)" in say(f"zeig {number}")
    assert keep.answers(say.conn, M2) == {} and "Swarovski" not in say(f"zeig {number}", me=M2)
    say(f"antwort {number}: Zu dritt")
    assert "nicht aufgehoben" not in finish(say, claude, schritte=[])
    assert "Dazu gesagt: Zu dritt" in say(f"zeig {number}", me=M2)


def ring(sent: Any, whole: bool) -> dict[str, Any]:
    """Claude plans a present for the one who writes. With `whole` it says so of the plan too."""
    who = tag(sent, "Erika Muster")
    return {
        "schritte": [new_step("Ring holen", "2027-02-03", geschenk_fuer=who)],
        **({"geschenk_fuer": who} if whole else {}),
    }


@pytest.mark.parametrize("whole", [False, True])
@pytest.mark.parametrize("is_active", [False, True])
def test_the_one_who_gets_a_present_cannot_notice(tmp_path: Path, claude: Fake, is_active: bool, whole: bool) -> None:
    """Every reply is the same, letter by letter, whether Claude has planned a present for this parent or not."""
    heard = []
    for has_gift in (False, True):
        folder = tmp_path / str(has_gift)
        folder.mkdir()
        for db in family_store(folder):
            link(db, "Erika Muster", "Jonas Muster")
            say, made = Chat(db), plan("Weihnachten", questions=("Wer geht mit?", "Wer kocht?"))
            number = running(db, questions=made.questions, title="Weihnachten") if is_active else add(db, made)
            old = [new_step(one.text, one.due_on.isoformat()) for one in made.steps]

            def reply(sent: Any, gift: bool = has_gift, old: Any = old) -> dict[str, Any]:
                base = answer(fragen=[], titel="Weihnachten", anlass="Weihnachten")
                own = ring(sent, whole) if gift else {"schritte": []}
                # a proposal that Claude calls a present as a whole stays as it is, also its questions
                settled = [sent.texts.index("Wer geht mit?") + 1] if is_active or not whole else []
                return base | own | {"schritte": [*old, *own["schritte"]], "geklaert": settled}

            claude.answers.append(reply)
            texts = [say(f"antwort {number}: Zu dritt"), say("fertig"), say(KNOWN)]
            heard.append([*texts, *(say(f"zeig {n}") for n in range(number, number + 9))])
            others = say(KNOWN, me=M2) + "".join(say(f"zeig {n}", me=M2) for n in open_plans(db, M2))
            assert ("Ring holen" in others) is has_gift
            [(home, _)] = keep.answers(db, M2).items()  # both may read it, and not beside the present
            assert not stored(db, home, M1).private
        chat_plans._states.clear()
    assert heard[0] == heard[1] and any("Zu dritt" in text for text in heard[0][3:])


def test_an_answer_to_a_private_extension_stays_with_its_writer(say: Chat, claude: Fake) -> None:
    number = running(say.conn)
    extra = add(say.conn, plan("Turnfest", questions=("Wer kocht?",)), private=True)
    memory.set_marker(say.conn, f"extends-{extra}", str(number))
    say(f"antwort {extra}: Tante Trude")
    finish(say, claude)
    [mine] = [n for n in open_plans(say.conn) if stored(say.conn, n, M1).private]
    assert told(say.conn, mine) == [("Wer kocht?", "Tante Trude")] and "Trude" in say(f"zeig {mine}")
    for text in (f"zeig {mine}", f"zeig {number}", KNOWN, "Was ist mit Trude?", "Vergiss Trude"):
        assert "Tante" not in say(text, me=M2) and "Antworten:" not in say(text, me=M2), text


def test_a_private_plan_with_answers_shows_only_to_its_owner(say: Chat) -> None:
    number = running(say.conn, "Turnfest", ("Wo feiert ihr?", HALL), private=True)
    say.engine = None  # what is not understood here would go to Claude
    asked = f"Was ist mit der {HALL}?"
    assert f"„Wo feiert ihr?“ {HALL}" in say(f"zeig {number}")
    assert f"Zu {number} „Turnfest“ hast du gesagt: „Wo feiert ihr?“ {HALL}" in say(asked)
    assert [keep.answers(say.conn, who) for who in (M2, SHARED)] == [{}, {}]
    known = f"Antworten: Zu 1 Vorhaben habe ich deine Antworten aufgehoben. Ansehen: zeig {number}."
    assert known in say(KNOWN)
    assert say(f"zeig {number}", me=M2) == say("zeig 999", me=M2).replace("999", str(number))
    assert "Antworten:" not in say(KNOWN, me=M2) and "gesagt" not in say(asked, me=M2)
    # a plan for both is written anew: what was answered to other plans stays there, and stays with whom it was
    his = running(say.conn, "Angelfest", ("Wer kommt mit?", "Onkel Theo"), private=True, by=M2)
    beside = running(say.conn, "Fasching", (None, "mit dem Bus"))
    shared = add(say.conn, plan("Zoo"))
    changed = memory.propose_change(say.conn, M1, shared, plan("Zoo", note="mit Picknick"), health=False, now=NOW + 60)
    assert changed not in (None, shared)
    assert told(say.conn, number) == [("Wo feiert ihr?", HALL)]
    assert told(say.conn, his, M2) == [("Wer kommt mit?", "Onkel Theo")]
    assert [set(keep.answers(say.conn, who)) for who in (M1, M2, SHARED)] == [{number, beside}, {his, beside}, {beside}]


def test_a_question_about_a_thing_finds_the_answer(say: Chat) -> None:
    say.engine = None
    number = running(say.conn, "Kindergeburtstag")
    before = say("Wann ist die Halle?")
    assert "gesagt" not in say("Was ist mit der Halle?")
    memory.keep_answers(say.conn, M1, number, [("Wo feiert ihr?", "In der Halle")], NOW)
    line = f"Zu {number} „Kindergeburtstag“ habt ihr gesagt: „Wo feiert ihr?“ In der Halle"
    assert line in say("Was ist mit der Halle?", me=M2)
    assert say("Wann ist die Halle?") == before


def test_an_answer_that_only_settles_a_question_of_a_running_plan_is_stored(say: Chat, claude: Fake) -> None:
    number = running(say.conn, questions=("Wer kocht?",))
    old = new_step(content(say.conn, number).steps[0].text, "2027-02-01")

    def settles(sent: Any) -> dict[str, Any]:
        return answer(old, fragen=[], geklaert=[sent.texts.index("Wer kocht?") + 1])

    claude.answers.append(settles)
    say(f"antwort {number}: Oma")
    say("fertig")
    assert open_plans(say.conn) == [] and memory.settled(say.conn, M1, number) == {0}
    assert told(say.conn, number) == [("Wer kocht?", "Oma")]


def test_an_answer_that_goes_when_moss_knows_a_word_is_said_to_be_gone(say: Chat, claude: Fake) -> None:
    say("plane Zwirbelfest am 20.2.")
    [number] = open_plans(say.conn)
    [word] = [one.id for one in memory.waiting_words(say.conn, M1)]
    claude.answers += [answer(schritte=[], fragen=[]), answer(fragen=[])]
    say(f"antwort {number}: 8 Kinder kommen")
    say("fertig")
    assert told(say.conn, number) == [(None, "8 Kinder kommen")]
    assert chat_plans.ANSWERS_GONE in say(f"ja {word}") and keep.answers(say.conn, M1) == {}


def test_health_is_never_stored(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    say(f"antwort {number}: Mika hat Fieber und braucht Fiebersaft")
    say("b: 8")
    finish(say, claude)
    assert [text for one in keep.answers(say.conn, M1).values() for text in one if "Fieber" in text.text] == []
    assert told(say.conn, open_plans(say.conn)[0]) == [("Wie viele kommen?", "8")]


def test_an_answer_goes_to_claude_once(say: Chat, claude: Fake) -> None:
    started(say, claude)
    say("a: im Schrebergarten")
    finish(say, claude, fragen=[question("Wer kocht?")])
    assert "Schrebergarten" in claude.text
    say("b: Oma")
    finish(say, claude)
    assert "Schrebergarten" not in claude.text and "Schrebergarten" in say(f"zeig {open_plans(say.conn)[0]}")


# ---- `Vergiss`, `nein` -----------------------------------------------------------------------------------------------


def with_all(conn: sqlite3.Connection, title: str) -> int:
    """A plan that has a row in each of the three tables, and the mark of a parent who has read of its new day."""
    number = running(conn, title, ("Wo?", HALL))
    assert keep.set_wait(conn, M1, first_step(conn, number), TODAY + timedelta(9), "Herrn Lampe", NOW)
    keep.set_moved(conn, number, 1, Moved(date(2027, 2, 11), "moved", date(2027, 2, 18)))
    memory.set_marker(conn, f"moved-{M1}-{number}", "2027-02-18")
    return number


def test_to_forget_a_plan_takes_everything_beside_it(say: Chat) -> None:
    calendar(say.conn)
    number, other = with_all(say.conn, "Turnfest"), with_all(say.conn, "Zeltlager")

    def left() -> tuple[int, ...]:
        counts = "(SELECT count(*) FROM plan_answer), (SELECT count(*) FROM plan_moved)"
        return say.conn.execute("SELECT :c, (SELECT count(*) FROM step_wait)".replace(":c", counts)).fetchone()

    assert left() == (2, 2, 2) and set(memory.marks(say.conn, M1, "moved")) == {number, other}
    assert "mit allen Schritten und mit euren Antworten" in say(f"Vergiss {number}")
    say("ja")
    assert left() == (1, 1, 1) and set(memory.marks(say.conn, M1, "moved")) == {other}
    assert told(say.conn, other) == [("Wo?", HALL)]


def test_to_forget_a_person_names_what_still_speaks_of_them(say: Chat) -> None:
    person = active(say.conn, memory.Fact("person", "Herr Huber", role="other"))
    runs = running(say.conn, "Turnfest", ("Wer hilft?", "Herr Huber"))
    done = running(say.conn, "Zeltlager", ("Wer hilft?", "Herr Huber"))
    memory.change_step(say.conn, M1, first_step(say.conn, done), "done", NOW)
    say.conn.execute("UPDATE entry SET status = 'done', finished_at = ? WHERE id = ?", (NOW, done))
    asked = running(say.conn, "Basar", ("Hilft Herr Huber?", "Ja"))
    waits = running(say.conn, "Fliesen")
    assert keep.set_wait(say.conn, M1, first_step(say.conn, waits), TODAY + timedelta(9), "Herrn Huber", NOW)
    other = running(say.conn, "Flohmarkt", ("Wer hilft?", "Herrn Lampe"))
    note = keep.note_thought(say.conn, M1, "Rezept mitnehmen", "Herr Huber", NOW, is_always=False)
    reply = say(f"Vergiss {person}")
    stays = reply.partition("„Herr Huber“")[2]
    assert all(str(n) in stays for n in (runs, done, note, asked, waits)) and f"{other} „Flohmarkt" not in reply


def test_a_rejected_proposal_keeps_no_answers(say: Chat, claude: Fake) -> None:
    started(say, claude)
    say(f"a: {HALL}")
    finish(say, claude)
    [number] = open_plans(say.conn)
    unmark(say.conn)
    say(f"nein {number}")
    assert say.conn.execute("SELECT count(*) FROM plan_answer").fetchone() == (0,) and is_marked(say.conn)


def test_what_a_message_has_deleted_leaves_the_file_in_the_next_round(
    say: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    number = add(say.conn, plan("Turnfest"))
    memory.keep_answers(say.conn, M1, number, [("Wo?", "Zwirbelhalle")], NOW)
    path = Path(say.conn.execute("PRAGMA database_list").fetchone()[2])

    def in_file() -> bool:
        return any(b"Zwirbelhalle" in one.read_bytes() for one in path.parent.glob(f"{path.name}*"))

    clock, tries, real = [NOW], [], main.scrub
    monkeypatch.setattr(main, "wall_clock", lambda: datetime.fromtimestamp(clock[0], TZ))
    tick, _ = main.connect(say.conn, Silent(), None, "cli", "local")
    say(f"nein {number}")
    assert in_file()

    def fails(conn: sqlite3.Connection) -> bool:
        tries.append(clock[0])
        return False

    monkeypatch.setattr(main, "scrub", fails)
    for clock[0] in (NOW, NOW + 30, NOW + main.SCRUB_AGAIN):  # it does not try again every 30 seconds
        tick()
    assert tries == [NOW, NOW + main.SCRUB_AGAIN] and in_file()
    monkeypatch.setattr(main, "scrub", real)
    clock[0] += main.SCRUB_AGAIN
    tick()
    assert not in_file() and not is_marked(say.conn)


def test_to_forget_an_extension_says_where_its_answers_are(say: Chat) -> None:
    number = running(say.conn, "Turnfest", ("Wer kocht?", "Oma"))
    extra = running(say.conn, "Turnfest", questions=("Wer kocht?",))
    memory.set_marker(say.conn, f"extends-{extra}", str(number))
    assert "Beantwortet:\n„Wer kocht?“ Oma" in say(f"zeig {extra}")
    assert f"Antworten dazu bleiben bei {number}." in say(f"Vergiss {extra}")
    say("ja")
    assert told(say.conn, number) == [("Wer kocht?", "Oma")]
    assert "bleiben bei" not in say(f"Vergiss {number}")


# ---- steps that wait -------------------------------------------------------------------------------------------------


def test_a_waiting_step_says_so_until_it_is_done(say: Chat) -> None:
    say.engine = None
    number = running(say.conn, "Fliesen", steps=(step("Fugen putzen"), step("Kleber kaufen")))
    waits = first_step(say.conn, number)
    assert keep.set_wait(say.conn, M1, waits, date(2027, 1, 29), "den Handwerker", NOW)
    line = "wartet auf „den Handwerker“ bis Fr 29.01."
    assert line in say("Was ist mit dem Handwerker?")
    unmark(say.conn)
    assert keep.set_wait(say.conn, M1, waits, date(2027, 1, 29), "den Maurer", NOW) and is_marked(say.conn)
    assert keep.set_wait(say.conn, M1, waits, date(2027, 1, 29), "den Handwerker", NOW)
    for me in (M1, M2):
        assert say(f"zeig {number}", me=me).count(line) == 1 and line in say("Was ist mit den Fugen?", me=me)
        assert "Wartet auf andere: 1 Schritt." in say(KNOWN, me=me)
    assert "wartet" not in say(f"zeig {number}", delay=15 * 86400)  # that day is over
    unmark(say.conn)
    say(f"erledigt {waits}")
    say("ja")  # its day is far away
    assert "wartet" not in say(f"zeig {number}") and "Wartet auf" not in say(KNOWN)
    assert is_marked(say.conn)


def test_a_thought_for_the_next_time_says_when(say: Chat) -> None:
    once = keep.note_thought(say.conn, M1, "Badekappe ist zu klein", "Schwimmen", NOW, is_always=False)
    each = keep.note_thought(say.conn, M1, "Haargummi", "Turnen", NOW, is_always=True)
    known = say("Was weißt du über Gedanken?")
    assert f"{once} „Badekappe ist zu klein“, beim nächsten „Schwimmen“, nur für dich." in known
    assert f"{each} „Haargummi“, jedes Mal bei „Turnen“, nur für dich." in known
    keep.told(say.conn, M1, [once, each], TODAY)
    known = say("Was weißt du über Gedanken?")
    assert "beim nächsten „Schwimmen“, schon genannt, nur für dich." in known and known.count("schon genannt") == 1
    assert "Badekappe" not in say("Was weißt du über Gedanken?", me=M2)


# ---- a date that has moved -------------------------------------------------------------------------------------------


def test_zeig_names_the_new_day_to_the_one_who_may_know_it(say: Chat) -> None:
    calendar(say.conn, member=M1)
    number = running(say.conn)
    refused = say(f"verschiebe {number} auf 20.2.")
    keep.set_moved(say.conn, number, 1, Moved(date(2027, 2, 11), "moved", date(2027, 2, 18)))
    line = (
        "Der Termin liegt jetzt am Do 18.02. statt am Do 11.02. Den neuen Tag lest ihr dann beide. "
        f"Alles mitnehmen: nimm {number} mit"
    )
    assert say(f"verschiebe {number} auf 20.2.") == f"{refused}\n{line}"
    assert memory.marks(say.conn, M1, "moved") == {number: "2027-02-18"}  # this parent has read it
    say.conn.execute("DELETE FROM app_meta WHERE key = ?", (f"moved-{M1}-{number}",))
    assert line in say(f"zeig {number}") and memory.marks(say.conn, M1, "moved") == {number: "2027-02-18"}
    for text in (f"zeig {number}", f"verschiebe {number} auf 20.2."):
        assert "nimm" not in say(text, me=M2)
    assert memory.marks(say.conn, M2, "moved") == {}


@pytest.mark.parametrize(
    ("state", "line"),
    [
        (
            "unclear",
            "Der Termin steht nicht mehr am Do 11.02. im Kalender, den neuen Tag kann ich nicht sicher zuordnen. "
            "Schreib ihn: nimm {n} mit auf …",
        ),
        (
            "gone",
            "Der Termin am Do 11.02. steht nicht mehr im Kalender. Gilt er noch? Wenn nicht: Vergiss {n}. "
            "Neuer Tag: nimm {n} mit auf …",
        ),
    ],
)
def test_zeig_says_when_the_new_day_is_not_known(say: Chat, state: Any, line: str) -> None:
    calendar(say.conn)
    number = running(say.conn)
    keep.set_moved(say.conn, number, 1, Moved(date(2027, 2, 11), state))
    for me in (M1, M2):
        assert line.format(n=number) in say(f"zeig {number}", me=me)
        assert memory.marks(say.conn, me, "moved") == {number: "1" if state == "unclear" else "0"}


def test_a_moved_date_is_known_only_from_calendars_that_one_sees(say: Chat) -> None:
    old, new, other = date(2027, 2, 11), date(2027, 2, 18), date(2027, 2, 19)
    calendar(say.conn, 1, M1)
    calendar(say.conn, 2, M2)
    number = running(say.conn)
    keep.set_moved(say.conn, number, 1, Moved(old, "moved", new))

    def known(today: date = TODAY) -> list[Moved | None]:
        return [keep.moved(say.conn, viewer, today).get(number) for viewer in (M1, M2, SHARED)]

    assert known() == [Moved(old, "moved", new), None, None]
    assert known(new)[0] is not None and known(new + timedelta(1))[0] is None  # until the new day is over
    keep.set_moved(say.conn, number, 2, Moved(old, "moved", other))
    assert known() == [Moved(old, "moved", new), Moved(old, "moved", other), None]
    keep.set_moved(say.conn, number, 2, Moved(old, "moved", new))
    assert known() == [Moved(old, "moved", new)] * 3  # both calendars say the same
    # but neither parent learns that it is in the calendar of the other
    assert "Den neuen Tag lest ihr dann beide." in say(f"zeig {number}")
    say.conn.execute("INSERT INTO appointment VALUES (1, '2027-02-10', '2027-02-12', NULL, 'Turnfest')")
    assert known()[0] is not None  # it began before the old day: this is the one that has moved
    calendar(say.conn, 3)
    keep.set_moved(say.conn, number, 3, Moved(old, "moved", other))
    assert known()[:2] == [Moved(old, "unclear")] * 2
    say.conn.execute("INSERT INTO appointment VALUES (2, '2027-02-11', NULL, NULL, 'Turnfest')")
    assert known()[1] is None and known()[0] is not None  # this parent still sees it on the old day


def test_a_new_day_that_only_the_own_calendar_has_is_called_so(say: Chat) -> None:
    """The calendar of both only says that the date is gone. Once it has the same day, there is nothing to tell."""
    calendar(say.conn, 1, M1)
    calendar(say.conn, 2)
    number = running(say.conn)
    moves, tells = Moved(date(2027, 2, 11), "moved", date(2027, 2, 18)), "Den neuen Tag lest ihr dann beide."
    keep.set_moved(say.conn, number, 1, moves)
    keep.set_moved(say.conn, number, 2, Moved(date(2027, 2, 11), "gone"))
    assert tells in say(f"zeig {number}")
    other = say(f"zeig {number}", me=M2)
    assert "steht nicht mehr im Kalender" in other and "18.02." not in other and tells not in other
    keep.set_moved(say.conn, number, 2, moves)
    assert "18.02." in (both := say(f"zeig {number}")) and tells not in both


def test_an_extension_is_silent_while_its_plan_has_a_new_day(say: Chat) -> None:
    calendar(say.conn, member=M2)
    number = running(say.conn)
    extra = running(say.conn, private=True, by=M2)
    memory.set_marker(say.conn, f"extends-{extra}", str(number))
    for one in (number, extra):
        keep.set_moved(say.conn, one, 1, Moved(date(2027, 2, 11), "gone"))
    assert set(keep.moved(say.conn, M2, TODAY)) == {number} and keep.moved(say.conn, M1, TODAY) == {}
    keep.drop_moved(say.conn, number)
    assert set(keep.moved(say.conn, M2, TODAY)) == {extra} and keep.moved(say.conn, M1, TODAY) == {}


def test_the_calendar_of_a_parent_who_is_gone_says_nothing_more(say: Chat) -> None:
    calendar(say.conn, 1, M1)
    calendar(say.conn, 2, M2)
    number = running(say.conn)
    for one in (1, 2):
        keep.set_moved(say.conn, number, one, Moved(date(2027, 2, 11), "gone"))
    say.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    store.drop_appointments_of_inactive(say.conn)
    assert set(keep.moved_in(say.conn, 1)) == {number} and keep.moved_in(say.conn, 2) == {}


# ---- `plane das`, and the forms of W7 --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Kopf leeren: Turnbeutel suchen, Zeltlager am 20.2.",
        "37 wartet noch auf den Handwerker",
        "Beim nächsten Schwimmen:",
    ],
)
def test_what_a_part_has_taken_is_no_text_for_plane_das(say: Chat, claude: Fake, text: str) -> None:
    claude.answers.append(answer(fragen=[]))
    say(text)
    assert "Welchen Text meinst du?" in say("plane das") and claude.sent == []
    say("Wir gehen am 20.2. ins Theater")
    assert say("plane das").startswith("Vorschlag ") and len(claude.sent) == 1


# ---- the forms are read in one place ---------------------------------------------------------------------------------

NEARLY_WAITS = (
    "37 warte auf den Handwerker",
    "37 wartet noch auf den Handwerker",
    "37: wartet auf den Handwerker",
    "Nr. 37 wartet auf den Handwerker",
    "wartet 37 auf den Handwerker",
    "37 und 38 warten auf den Handwerker",
    "die 4 wartet auf den Handwerker",
    "4 muss auf den Handwerker warten",
)


NEARLY_NEXT = (
    "Beim nächsten Schwimmen Badekappe einpacken",
    "Beim nächsten mal Schwimmen Badekappe einpacken",
    "Beim nächten Schwimmen: Badekappe",
    "Beim nächtsen Schwimmen: Badekappe",
    "Bem nächsten Schwimmen: Badekappe",
    "Zur nächsten Probe: Noten mitnehmen",
    "Zum nächsten Schwimmen: Badekappe",
    "Nächstes Schwimmen: Badekappe",
    "Nächstes Mal Schwimmen: Badekappe",
    "Nächstes Mal: Badekappe einpacken",
    "Nächstes Mal: Beim nächsten Schwimmen: Badekappe einpacken",
    "Das nächste Mal beim Schwimmen: Badekappe",
    "Wenn wieder Schwimmen: Badekappe",
    "Wenn der Kita-Fotograf wieder kommt: Haare kämmen",
    "Immer beim Schwimmen: Badekappe",
)
ORDINARY = (
    "3 Kinder warten auf den Bus",
    "warte 5 Minuten",
    "Beim nächsten Mal bringe ich Kuchen mit",
    "Beim nächsten Mal: Kuchen",
    "Nächstes Mal bringe ich Kuchen mit",
    "Nächste Woche kommen alle",
    "Nächstes Jahr wird sie 6",
    "Nächste Woche: 8 Kinder",
    "Zum nächsten Wochenende",
    "Oma bringt wieder Kuchen: Käsekuchen",
    "Immer draußen: Garten",
    "Wir feiern wieder im Garten",
)


def test_the_words_of_the_next_time_are_read_exactly(say: Chat, claude: Fake) -> None:
    started(say, claude)  # so that nearly the same would count too

    def read(text: str) -> tuple[Any, ...] | None:
        form = chat_forms.read(text, M1, NOW)
        return None if form is None else (form.kind, form.what, form.text, form.is_always, form.is_nearly)

    for text in ("Jedes Mal beim Schwimmen: Kappe", "Beim Schwimmen jedes Mal: Kappe"):
        assert read(text) == ("next", "Schwimmen", "Kappe", True, False), text
    assert read("Beim nächsten Schwimmen: Kappe") == ("next", "Schwimmen", "Kappe", False, False)
    assert read("Wenn wieder Kita-Fotograf da ist: Kamm") == ("next", "Kita-Fotograf", "Kamm", False, False)
    assert read("Beim nächsten Schwimmen: Erinnere mich morgen um 15 Uhr an das Paket") is None


def test_a_letter_that_begins_like_it_stays_for_plane_das(say: Chat, claude: Fake) -> None:
    claude.answers.append(answer(fragen=[]))
    say("Beim nächsten Elternabend: " + "Wir gehen am 20.2. ins Theater, und alle kommen mit. " * 9)
    assert say("plane das").startswith("Vorschlag ") and len(claude.sent) == 1


def test_what_is_nearly_a_command_is_no_answer_to_a_plan(say: Chat, claude: Fake) -> None:
    started(say, claude)
    for text in NEARLY_WAITS:
        assert "wartet auf …, bis …" in say(text), text
    for text in NEARLY_NEXT:
        assert "Doppelpunkt" in say(text), text
    assert chat_plans._answers(say.conn, M1) == {} and len(claude.sent) == 1


def test_what_only_sounds_like_a_command_is_answered_as_before(say: Chat, claude: Fake) -> None:
    started(say, claude)
    for text in ORDINARY:
        assert say(text).startswith("Notiert für „Theater“"), text
    say.engine = None  # and once the day for the answers is over, a sentence without its colon is no command
    late = say("Beim nächsten Schwimmen Badekappe einpacken", delay=24 * 3600 + 60)
    assert "Doppelpunkt" not in late and "Notiert" not in late


@pytest.mark.parametrize("text", ["37 wartet auf " + "bis " * 2500, "Beim nächsten " + "Schwimmen " * 1000 + ": x"])
def test_a_very_long_message_costs_no_time_and_no_call(say: Chat, claude: Fake, text: str) -> None:
    begun = time.monotonic()
    form = chat_forms.read(text[:10_000], M1, NOW)
    assert time.monotonic() - begun < 0.5
    assert form is None or form.is_nearly
    say(text[:10_000])
    assert claude.sent == [] or not text.startswith("37")


# ---- part W9-10: what is noted stays ---------------------------------------------------------------------------------


def restarted(say: Chat) -> Chat:
    """A new connection to the same file, and nothing left in memory."""
    path = Path(say.conn.execute("PRAGMA database_list").fetchone()[2])
    say.conn.close()
    chat_plans._states.clear()
    chat_plans._newer.clear()
    return Chat(store.open_store(path))


def evening(conn: sqlite3.Connection, days: int = 0) -> dict[int, str]:
    sent: list[Any] = []
    at = datetime.combine(TODAY + timedelta(days), clock_time(18, 5), TZ)
    Round(conn, "cli", None, sent.append, chat_plans.end_talk, OFF).run(int(at.timestamp()))
    return {{"local": M1, "other": M2}[out.recipient.id]: out.text for out in sent if "Heute noch" in out.text}


def notes_in_file(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM plan_note").fetchone()[0])


def test_what_is_noted_survives_a_restart_for_its_writer_alone(say: Chat, claude: Fake) -> None:
    number = started(say, claude)
    other = active(say.conn, plan("Zeltlager"))
    say(f"antwort {other}: Zwirbelbrot", me=M2)
    seen = [f"zeig {number}", "zeig", KNOWN, "Was ist mit der Turnhalle?", f"Vergiss {number}", "nein"]
    before = [say(text, me=M2) for text in seen]
    texts = (f"antwort {number} a: {HALL}", "b: 8", f"antwort {other}: 7 Zelte", f"antwort {number} b: 9")
    for delay, text in enumerate(texts):
        assert "Notiert" in say(text, delay=delay)
    say = restarted(say)
    assert [say(text, me=M2) for text in seen] == before
    assert say("zurück") == f"Gestrichen: „9“. Es bleiben: „{HALL}“, „8“."
    say = restarted(say)
    said = finish(say, claude)
    assert f"„Wo?“ {HALL}" in said and "Zu einem anderen Vorhaben hast du noch Antworten." in said
    asked = claude.sent[-1].texts
    assert asked[asked.index("8") - 2 : asked.index("8")] == ("Wie viele kommen?", "Antwort der Eltern:")
    assert "Zelte" not in claude.text and "Zwirbel" not in claude.text and is_marked(say.conn)
    assert say("zurück").startswith("Gestrichen: „7 Zelte“.")
    assert say("fertig").startswith("Du hast noch nichts geantwortet.") and notes_in_file(say.conn) == 1  # the other's


def test_the_evening_question_comes_once_also_across_a_restart(say: Chat, claude: Fake) -> None:
    number = active(say.conn, plan("Turnfest"))
    work = (memory.Step(f"Karte {n} holen", TODAY + timedelta(n), True, "both") for n in range(5))
    active(say.conn, plan("Zoo", steps=tuple(work)))
    say(f"antwort {number}: 8 Kinder")
    say = restarted(say)
    first = evening(say.conn)
    assert "Zu „Turnfest“ hast du mir eine Antwort gegeben" in first[M1] and "Turnfest" not in first[M2]
    claude.answers.append(answer(schritte=[], fragen=[]))
    say("ja", delay=11 * 3600)
    assert "8 Kinder" in claude.text and notes_in_file(say.conn) == 0
    assert told(say.conn, number, M2) == [(None, "8 Kinder")]
    say(f"antwort {number}: 15 bis 18 Uhr", delay=12 * 3600)
    assert "Turnfest" in evening(say.conn, 1)[M1]
    say = restarted(say)
    assert "Turnfest" not in evening(say.conn, 3)[M1]  # the second day is a Sunday
    say(f"antwort {number}: bei uns", delay=3 * 86400 + 12 * 3600)
    say = restarted(say)
    assert "2 Antworten gegeben" in evening(say.conn, 4)[M1]


def test_notes_go_when_their_plan_goes(say: Chat, claude: Fake) -> None:
    """Told by the other parent, by its end, and by nothing else: a new version takes them along."""

    def noted(title: str, **more: Any) -> int:
        number = add(say.conn, plan(title, **more))
        assert "Notiert" in say(f"antwort {number}: Zwirbelhalle")
        unmark(say.conn)
        return number

    number = noted("Turnfest")
    memory.set_marker(say.conn, f"shown-{M2}-{number}", TODAY.isoformat())
    say(f"ich {first_step(say.conn, number)}", me=M2)  # a new version of the proposal
    [new] = open_plans(say.conn)
    assert new != number and [*memory.notes(say.conn, M1)] == [new]
    memory.set_marker(say.conn, f"shown-{M2}-{new}", TODAY.isoformat())
    assert "Zwirbel" not in say(f"nein {new}", me=M2)
    assert notes_in_file(say.conn) == 0 and is_marked(say.conn)
    number = noted("Basar")
    say(f"Vergiss {number}", me=M2)
    assert "Vergessen" in say("ja", me=M2) and notes_in_file(say.conn) == 0
    noted("Zeltlager")
    running(say.conn, "Fliesen")
    day = plan().target_on
    for at, left in ((day, 1), (day + timedelta(1), 0)):
        memory.clear_passing(say.conn, int(datetime.combine(at, clock_time(12), TZ).timestamp()))
        assert notes_in_file(say.conn) == left and is_marked(say.conn) is not left
    done = running(say.conn, "Flohmarkt")
    say(f"antwort {done}: Zwirbelhalle")
    say.conn.execute("UPDATE entry SET status = 'done', finished_at = ? WHERE id = ?", (NOW, done))
    for later, left in ((3600, 1), (25 * 3600, 0)):  # for a day `zurück` can open it again
        memory.clear_passing(say.conn, NOW + later)
        assert notes_in_file(say.conn) == left


def test_a_store_without_notes_gets_the_table_and_keeps_its_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "old.db"
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:17])
        old = store.open_store(path)
        old.execute("INSERT INTO member (id, channel, address, role) VALUES (?, 'cli', 'local', 'parent')", (M1,))
        number = active(old, plan("Turnfest"))
        old.execute("INSERT INTO plan_answer VALUES (1, ?, 'Wo?', 'Turnhalle', '2027-01-15')", (number,))
        old.close()
    new = store.open_store(path)
    assert new.execute("SELECT * FROM plan_answer").fetchall() == [(1, number, "Wo?", HALL, "2027-01-15", None)]
    assert told(new, number, M2) == [("Wo?", HALL)] and notes_in_file(new) == 0
    new.close()


def test_a_harmless_note_is_kept_for_both_and_a_doubtful_one_for_its_writer(say: Chat, claude: Fake) -> None:
    """Day 13 of the trial week: Claude has nothing new, and the answer names somebody nobody knows."""
    paul = "Paul kommt doch nicht, sind jetzt 7 Kinder"
    for title, text, claims, is_shared in (
        ("Kindergeburtstag von Mika", paul, {"geschenk_fuer": "jemand anderes"}, True),
        ("Kindergeburtstag von Mika", "8 Kinder am 10.2., bei uns", {}, True),
        (
            "Kindergeburtstag von Mika",
            f"Am {plan().target_on:%d.%m.} holen wir die Getränke",
            {},
            True,
        ),  # the day of the plan
        ("Kindergeburtstag von Mika", "Am 10.2. holen wir die Getränke", {}, False),
        ("Kindergeburtstag von Mika", "Am 10.2. hole ich den Ring ab", {}, False),
        ("Kindergeburtstag von Mika", "Swarovski kommt doch nicht mehr rechtzeitig", {}, False),
        ("Kindergeburtstag von Mika", "Dyson kommt doch erst später", {}, False),
        ("Kindergeburtstag von Mika", "Sandra kommt mit das weiß noch keiner", {}, False),
        ("Kindergeburtstag von Mika", "Sandra kommt mit, wir haben uns getrennt", {}, False),
        ("Kindergeburtstag von Mika", paul, {"geschenk_fuer": "unklar"}, False),
        ("Kindergeburtstag von Mika", paul, {"warum_fuer": "beide"}, False),
        ("Kindergeburtstag von Mika", "Die Swarovskikette kommt doch nicht", {}, False),
        ("Kindergeburtstag von Mika", "Paul kommt nicht, Moncler ist bestellt", {}, False),
        ("Kindergeburtstag von Mika", "Die Swarovskikette ist bestellt", {}, False),
        ("Fest mit Papa", paul, {}, False),
    ):
        number = running(say.conn, title)
        memory.add_notes(say.conn, M1, number, [(None, text)], NOW)  # past the first check, which may ask
        claude.answers.append(answer(schritte=[], fragen=[], **claims))
        reply = say("fertig")
        assert ("nur für dich aufgehoben" in reply) is not is_shared, (text, reply)
        assert ("Deine Antwort steht jetzt dabei." in reply) is is_shared, (text, reply)
        assert told(say.conn, number) == [(None, text)] and notes_in_file(say.conn) == 0
        assert (text in say(f"zeig {number}", me=M2)) is is_shared, text


def test_what_is_kept_for_one_parent_never_shows_to_the_other(say: Chat, claude: Fake) -> None:
    number = running(say.conn, "Turnfest", ("Wo?", HALL), questions=("Wo?",))
    asked = [f"zeig {number}", KNOWN, "Was ist mit Swarovski?", f"Vergiss {number}", "nein"]
    before = [say(text, me=M2) for text in asked]
    assert memory.keep_answers(say.conn, M1, number, [("Wo?", "Swarovski Laden")], NOW, alone=True)
    say = restarted(say)
    assert [say(text, me=M2) for text in asked] == before
    assert told(say.conn, number) == [("Wo?", HALL), ("Wo?", "Swarovski Laden")]
    assert "Swarovski Laden (nur für dich)" in say(f"zeig {number}")
    claude.answers.append({"text": "Kommt!", "luecken": []})
    say(f"vorbereiten {number}: Einladung")
    assert HALL in claude.text and "Laden" not in claude.text
    assert "Swarovski Laden" in only_own.of(say.conn, M1, TODAY).kept
    memory.keep_answers(say.conn, M1, number, [("Wo?", "Im Garten")], NOW)
    assert told(say.conn, number) == told(say.conn, number, M2) == [("Wo?", "Im Garten")]


def silent(say: Chat, claude: Fake, **more: Any) -> str:
    claude.answers.append(answer(schritte=[], fragen=[]))
    return say("fertig", **more)


def test_a_long_note_is_kept_and_one_too_long_is_named_so(say: Chat, claude: Fake) -> None:
    number, text = running(say.conn, "Turnfest"), ("Kinder und Kuchen, " * 300)
    for length in (500, 501, memory.MAX_NOTE):
        assert "Notiert" in say(f"antwort {number}: {text[: length - 1]}.")
        [[note]] = memory.notes(say.conn, M1).values()
        assert len(note.text) == length
        assert "Gestrichen" in say("zurück")
    said = say(f"antwort {number}: {text[: memory.MAX_NOTE]}.")
    assert "Das ist zu lang: 5001 Zeichen, höchstens 5000 gehen." in said and notes_in_file(say.conn) == 0
    say(f"antwort {number}: {text[:599]}.")
    said = silent(say, claude)
    assert "Deine Antwort steht jetzt dabei. Von einer langen Antwort sind es nur die ersten 500 Zeichen." in said
    assert f"{text[:599]}." in claude.text


def test_a_parent_can_share_what_moss_has_kept_for_one(say: Chat, claude: Fake) -> None:
    number, text = running(say.conn, "Turnfest"), "Lina bringt Muffins mit"
    say(f"antwort {number}: 8 Kinder")
    say(f"antwort {number}: {text}")
    said = silent(say, claude)
    assert "Deine Antworten habe ich nur für dich aufgehoben" in said and "Deine Antwort " not in said
    assert f"schreib zum Beispiel: antwort {number}: 8 Kinder" in said and told(say.conn, number, M2) == []
    claude.answers.append({"text": "Kommt!", "luecken": []})
    assert "Was ich dazu nur für dich aufgehoben habe, steht nicht darin." in say(f"vorbereiten {number}: Einladung")
    claude.answers.append({"text": "Kommt!", "luecken": []})
    assert "aufgehoben" not in say(f"vorbereiten {number}: Einladung", me=M2)
    say(f"antwort {number}: 8 Kinder")  # that command was named too long ago
    assert told(say.conn, number, M2) == []
    assert "Ihr könnt es beide lesen." in say(f"antwort {number}: 8 Kinder")
    assert told(say.conn, number, M2) == [(None, "8 Kinder")] and notes_in_file(say.conn) == 0
    assert told(say.conn, number) == [(None, text), (None, "8 Kinder")]
    claude.answers.append({"text": "Kommt!", "luecken": []})
    assert "aufgehoben" not in say(f"vorbereiten {number}: Einladung", me=M2)
    assert f"schreib: antwort {number}: {text}" in say(f"antwort {number}: {text}") and len(claude.sent) == 4
    memory.add_notes(say.conn, M1, number, [(None, text)], NOW)
    silent(say, claude)
    assert told(say.conn, number) == [(None, "8 Kinder"), (None, text)]  # not twice


def test_a_note_goes_with_the_result_it_led_to(say: Chat, claude: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    """If the answer cannot be stored the note stays, and the other way round nothing is there twice."""
    number = running(say.conn, "Turnfest")
    say(f"antwort {number}: 8 Kinder")
    with monkeypatch.context() as m:
        m.setattr(memory, "keep_answers", lambda *_, **__: 1 / 0)
        assert "Was du geantwortet hast, habe ich noch." in silent(say, claude)
    assert notes_in_file(say.conn) == 1 and told(say.conn, number) == []
    with monkeypatch.context() as m:
        m.setattr(chat_plans, "_after_a_run", lambda *_, **__: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            silent(say, claude)
    assert notes_in_file(say.conn) == 0 and told(say.conn, number) == [(None, "8 Kinder")]


def test_a_plan_that_is_done_keeps_its_notes_for_a_reopening(say: Chat, claude: Fake) -> None:
    other = running(say.conn, "Zeltlager")
    number = running(say.conn, "Turnfest")
    say(f"antwort {other}: 7 Zelte")
    say(f"antwort {number}: 8 Kinder")
    for one in stored(say.conn, number).content.steps:
        memory.change_step(say.conn, M1, one.id, "done", NOW)
    assert stored(say.conn, number).status == "done"
    assert "anderen Vorhaben" not in silent(say, claude, delay=30)  # it does not stand before the other one
    assert told(say.conn, other) == [(None, "7 Zelte")]
    assert "„Turnfest“ ist schon fertig." in say("fertig", delay=40) and notes_in_file(say.conn) == 1
    assert "8 Kinder" not in say(f"zeig {number}", me=M2)
