"""Part W9-1: the first two weeks. The rows are those of the plan; each was seen red once with its fault built in.

Anna is M1 and Jonas is M2. 2027: 1 February is a Monday, 7 and 14 February are Sundays.
"""

import itertools
import sqlite3
from collections.abc import Callable, Iterator
from datetime import time, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World
from llm_world import ScriptedClaude, make_engine
from memory_world import person, plan, rhythm, step, stock
from test_agenda import MINE, add, at, d, todo
from test_keep import rows, v12_store
from test_notify import DAY, OFF, Live

from moss import __main__ as entry
from moss import (
    agenda,
    auth,
    backup,
    brain,
    briefing,
    chat,
    chat_plans,
    cli_text,
    keep,
    late,
    memory,
    pilot,
    receipt,
    scheduler,
    settling,
    store,
    visits,
)
from moss.channel import Inbound, NotSent, Outbound, Sender
from moss.memory import Fact, Option

NEW_TABLES = ("settling", "settling_question", "briefing_time", "pilot_count")
WHO = "beide oder wechselnd."
SENDERS = {M1: Sender("cli", "local"), M2: Sender("cli", "other")}


class Home(Live):
    """Both parents, with briefings and a chat."""

    @property
    def conn(self) -> sqlite3.Connection:
        return self.w.conn

    def say(
        self, text: str, when: str | None = None, member: int = M1, claude: ScriptedClaude | None = None, **more: Any
    ) -> str:
        if when is not None:
            self.now = int(at(when).timestamp())
        clock = at("02-01 00:00").fromtimestamp(self.now, scheduler.TZ)
        if claude is not None:  # the door asks for the day: with another one it calls nobody
            more["engine"] = make_engine(claude, wall_start=clock).engine
        out = chat.respond(self.conn, member, Inbound(SENDERS[member], text), clock, **more)
        return "\n".join(one.text for one in out)  # the first hello is a message of its own

    def morning(self, day: str, member: int = M1, clock: str = "06:45") -> str:
        """What this parent gets in the round at that time."""
        before = len(self.sent)
        self.go(f"{day} {clock}")
        return "\n".join(text for who, _, text in self.sent[before:] if who == member)

    def ask(self, topic: settling.Topic, when: str = "02-02 06:45", member: int = M1) -> None:
        """Past the first day, and only this question is open."""
        self.conn.execute("DELETE FROM settling_question WHERE member_id = ?", (member,))
        self.past_the_first_day(member)
        self.conn.execute("DELETE FROM settling_question WHERE member_id = ? AND topic = ?", (member, topic))
        settling._put(self.conn, member, topic, int(at(when).timestamp()))

    def begun(self, member: int = M1) -> Any:
        return self.conn.execute("SELECT begun_at FROM settling WHERE member_id = ?", (member,)).fetchone()

    def states(self, member: int = M1) -> dict[str, tuple[int, str, str | None]]:
        found = self.conn.execute(
            "SELECT topic, tries, state, answer FROM settling_question WHERE member_id = ?", (member,)
        )
        return {topic: rest for topic, *rest in map(list, found)}  # type: ignore[misc]

    def past_the_first_day(self, *members: int) -> None:
        """Begun on Monday, 1 February, and everything of that day is answered."""
        for member in members or (M1,):
            settling.begin(self.conn, member, int(at("02-01 20:00").timestamp()))
            for topic in settling._FIRST_DAY:
                settling._settle(self.conn, member, topic, int(at("02-01 20:00").timestamp()))

    def set_time(self, member: int, clock: str, now: str) -> None:
        last = memory.marker(self.conn, f"daily-{member}")
        scheduler.set_morning(self.conn, member, time.fromisoformat(clock), at(now), None if last is None else d(last))

    def counts(self) -> dict[str, int]:
        return dict(self.conn.execute("SELECT what, n FROM pilot_count").fetchall())

    def agree(self) -> None:
        for member in (M1, M2):
            settling.begin(self.conn, member, 0)
        self.conn.execute("UPDATE settling SET agreed_at = ?", (self.now,))


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Home]:
    w = World(tmp_path)
    w.conn.execute("DELETE FROM settling")
    yield Home(w)
    w.close()


@pytest.fixture
def fresh(tmp_path: Path) -> Iterator[Callable[[], Home]]:
    """A new store for each play."""
    homes: list[Home] = []

    def make() -> Home:
        folder = tmp_path / str(len(homes))
        folder.mkdir()
        receipt.begin(0)
        homes.append(Home(World(folder)))
        homes[-1].conn.execute("DELETE FROM settling")
        return homes[-1]

    yield make
    for home in homes:
        home.w.close()


# ---- schema 15 (rows 1 and 2) ------------------------------------------------------------------------------------


def test_a_store_of_version_14_keeps_every_row_also_after_a_break(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, _ = v12_store(tmp_path, monkeypatch)

    def everything() -> dict[str, Any]:
        c = store.open_store(path)
        names = [name for (name,) in c.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")]
        found = {name: rows(c, name) for name in names}
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        c.close()
        return found

    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:14])
        before = everything()
        for last in range(1, len(NEW_TABLES) + 1):
            m.setattr(store, "MIGRATIONS", (*store.MIGRATIONS[:14], (*NEW_15[:last], "BOGUS STATEMENT")))
            with pytest.raises(store.StoreError):
                store.open_store(path)
            m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:14])
            assert everything() == before
    # so nobody has begun, no week has left anything, and no reminder is private
    before |= {name: [(*row, 0) for row in before[name]] for name in ("reminder", "pending")}
    assert everything() == before | {
        name: [] for name in (*NEW_TABLES, "week_later", "plan_note", "who_goes", "waiting_order", "plan_question")
    } | {"calendar_target": [], "entered": []}


NEW_15 = store.MIGRATIONS[14]


def test_the_limits_of_the_new_tables(home: Home) -> None:
    good = {
        "settling": "(7351, 5, NULL, 5, -1, '2027-02-14')",
        "settling_question": "(7351, 'missing', 2, 5, 1, 'answered', 'Müll')",
        "briefing_time": "(7351, '2027-02-01', '11:00')",
        "pilot_count": "('2027-05', 'slow', 1)",
    }
    bad = {
        "settling": ("(7352, 5, NULL, 2, NULL, NULL)", "(1, 5, NULL, NULL, NULL, NULL)"),
        "settling_question": (
            "(7352, 'school', 0, 5, 1, 'answered', 'Müll')",
            "(7352, 'school', 1, 5, 1, 'open', NULL)",
            "(7352, 'school', 0, 5, 3, 'open', NULL)",
            "(7352, 'school', 0, 5, 1, 'open', 'me')",
        ),
        "briefing_time": ("(7351, '2027-02-02', '11:01')", "(7351, '2027-02-02', '05:59')"),
        "pilot_count": ("('2027-05', 'health', 1)", "('2027-02-01', 'code', 1)"),
    }
    for table, values in good.items():
        home.conn.execute(f"INSERT INTO {table} VALUES {values}")  # noqa: S608 - only constants
        for refused in bad[table]:
            with pytest.raises(sqlite3.IntegrityError):
                home.conn.execute(f"INSERT INTO {table} VALUES {refused}")  # noqa: S608 - only constants


# ---- the time of the morning briefing (rows 3 to 6) --------------------------------------------------------------


def test_a_yes_is_told_in_the_first_briefing_after_it_whatever_its_time(home: Home) -> None:
    """Anna at 06:00, Jonas at 09:00. The yes to the first rhythm comes at 06:30, the one to the second at 08:00."""
    home.set_time(M1, "06:00", "02-02 12:00")
    home.set_time(M2, "09:00", "02-02 12:00")
    home.go("02-03 06:00")
    add(home.w, rhythm("Tonne", first_on=d("02-04"), at=None), yes=at("02-03 06:30"))
    add(home.w, rhythm("Kekse", first_on=d("02-03"), lead_days=0, at=None), yes=at("02-03 08:00"))
    candles = step("Kerzen", due_on=d("02-03"), owner="both")
    add(home.w, plan("Kerzen", target_on=d("02-03"), steps=(candles,)), yes=at("02-03 06:30"))
    home.through("02-03 06:15", "02-04 12:00")
    told = [
        (who, when, [name for name in ("Tonne", "Kekse", "Kerzen") if name in text]) for who, when, text in home.sent
    ]
    assert [one for one in told if one[1][-5:] not in ("18:00", "19:00")] == [
        (M2, "02-03 09:00", ["Tonne", "Kekse", "Kerzen"]),
        (M1, "02-04 06:00", ["Tonne", "Kerzen"]),
        (M2, "02-04 09:00", ["Kerzen"]),
    ]
    # moss was off for weeks: a step that no briefing of this parent has told of yet is not too old
    names = [[item.text for item in agenda.daily(home.conn, m, d("02-20"), last_daily=d("02-03"))] for m in (M1, M2)]
    assert ["Kerzen" in found for found in names] == [True, False]


def test_one_briefing_a_day_and_nothing_lost_when_the_time_changes(home: Home) -> None:
    home.past_the_first_day(M1, M2)
    home.go("02-02 06:45")
    home.set_time(M1, "09:00", "02-02 07:00")  # the one of today is out
    home.set_time(M2, "07:00", "02-02 06:50")
    add(home.w, rhythm("Tonne", first_on=d("02-03"), at=None), yes=at("02-02 08:00"))
    home.through("02-02 07:00", "02-02 17:45")
    home.set_time(M2, "08:00", "02-03 06:30")  # still ahead: today already
    home.through("02-03 06:00", "02-03 17:45")
    assert home.to(M1, DAY) == ["02-02 06:45", "02-03 09:00"]
    assert home.to(M2, DAY) == ["02-02 06:45", "02-03 08:00"]
    assert all("Tonne" in text for _, when, text in home.sent if when.startswith("02-03"))
    yes = at("02-03 09:30")  # after the briefing of that day, and the next one comes a week later
    todo(home.w, "Kerzen", "02-03", yes=yes, **MINE)
    add(home.w, stock("Mehl", counted_on=d("02-01")), yes=yes)
    home.set_time(M1, "11:00", "02-03 17:50")
    text = home.morning("02-10", clock="11:00")
    assert "Kerzen" in text and "Mehl" in text


def test_a_late_briefing_holds_no_lapsed_offer_back_and_nobody_learns_its_time(home: Home) -> None:
    home.set_time(M2, "11:00", "02-02 12:00")
    night, due = (int(at(when).timestamp()) for when in ("02-02 23:50", "02-03 09:00"))
    home.conn.execute("INSERT INTO pending VALUES (?, 'Kerzen', ?, ?, NULL, 0)", (M2, due, night))
    home.through("02-03 06:00", "02-03 11:00")
    [(when, text)] = [(when, text) for who, when, text in home.sent if who == M2]
    assert when == "02-03 06:45" and "Magst du doch, " in text
    said = set()
    for clock in ("11:00", "06:00", "09:00"):
        home.set_time(M2, clock, "02-01 12:00")
        said.add(home.say("Ich bin heute bis Samstag weg", "02-03 08:00"))
        home.say("nein")
    assert len(said) == 1 and "liest im nächsten Morgenbriefing" in said.pop()
    assert "Termine vor 08:30 Uhr" in home.say("Briefing um 8:30")
    assert "Termine vor" not in home.say("Briefing um 8")


# ---- the first day -----------------------------------------------------------------------------------------------


def test_the_first_day_in_its_order(tmp_path: Path) -> None:
    home = Home(World(tmp_path, greeted=False))
    first = home.say("Hallo", "02-01 20:00")
    assert first.startswith(cli_text.WELCOME_TEXT) and "zurück" in first and "Pause" in first
    assert first.endswith(cli_text.QUESTION_TEXTS["self"])
    for _ in range(6):  # the family round alone, one question after the other
        assert settling.HEAD_TEXT not in home.say("Überspringen")
    assert home.say("Überspringen").endswith(f"\n{settling.HEAD_TEXT}")
    asked = home.say("Turnbeutel für Mika, Geschenk")  # without the two words in front
    assert "Turnbeutel für Mika" in asked and settling.TIME_TEXT[:20] not in asked
    kept = home.say("ja")
    assert "Notiert" in kept and kept.endswith(settling.TIME_TEXT.format(time="06:45"))
    assert [one.text for one in keep.thoughts(home.conn, M1)] == ["Turnbeutel für Mika", "Geschenk"]
    assert keep.thoughts(home.conn, M2) == ()
    for wrong in ("um 18", "5:59", "11:01 Uhr"):
        assert home.say(wrong) == settling.NO_SUCH_TIME_TEXT
    assert home.say("um 7") == (
        f"{settling.TIME_SET_TEXT.format(day='morgen', time='07:00')}{settling.TIME_CHANGE_TEXT}\n"
        f"{settling.COUNTS_TEXT}"
    )
    assert home.say("ja") == settling.COUNTS_YES_TEXT
    assert {topic: state for topic, (_, state, _) in home.states().items()} == dict.fromkeys(
        settling._FIRST_DAY, "answered"
    )
    assert home.states(M2) == {} and home.begun(M2) is None
    home.w.close()


@pytest.mark.parametrize(("said", "clock"), [("6 Uhr", "06:00"), ("11:00", "11:00"), ("halb 8", "07:30")])
def test_the_limits_of_the_time_belong_to_it(home: Home, said: str, clock: str) -> None:
    settling.begin(home.conn, M1, int(at("02-01 20:00").timestamp()))
    settling._put(home.conn, M1, "time", int(at("02-01 20:00").timestamp()))
    assert f"{clock} Uhr" in home.say(said, "02-01 20:01")
    assert scheduler.morning_on(home.conn, M1, d("02-02")) == time.fromisoformat(clock)
    assert scheduler.morning_on(home.conn, M2, d("02-02")) == scheduler.MORNING


class Claude(ScriptedClaude):
    """A real door with a played transport. It understands nothing and keeps what it was asked."""

    def send(self, body: bytes, deadline: float, most: int = 2) -> Any:
        self.script = [brain.Reading("unklar", None, None)]
        return super().send(body, deadline, most)


def test_stop_ends_the_first_day_and_the_mornings_go_on(home: Home) -> None:
    home.say("Hallo", "02-01 20:00")
    assert settling.HEAD_TEXT not in home.say("Schluss")
    assert settling.HEAD_TEXT not in home.say("Erinnere mich morgen um 15 Uhr an das Paket")
    assert settling.HEAD_TEXT not in home.say("ja")
    assert home.morning("02-02").endswith(settling.HEAD_TEXT)
    assert home.say("Überspringen", "02-02 12:00") == settling.SKIPPED_TEXT  # one question a day from now on


# ---- who has begun (rows 7 and 8) --------------------------------------------------------------------------------


def test_only_who_has_written_gets_questions_and_a_briefing_every_day(tmp_path: Path) -> None:
    home = Home(World(tmp_path, greeted=False))
    home.thinking = OFF._replace(is_on=False)
    home.restart()
    home.go("02-01 06:45", "02-02 06:45")
    assert home.begun() is None and [text[:5] for _, _, text in home.sent] == ["Hallo"] * 2
    assert [text for _, _, text in home.sent if "Claude" in text] == []  # there is no access
    home.say("Hilfe", "02-02 12:00")
    home.sent.clear()
    add(home.w, plan("Kinderfest", target_on=d("02-28"), steps=(step("Gäste einladen", due_on=d("02-03")),)))
    home.through("02-02 12:15", "02-16 12:00")
    # the step on its day, and then only whether the week was useful
    assert home.to(M2, DAY) == ["02-03 06:45", "02-08 06:45", "02-15 06:45"]
    assert home.to(M1, DAY) == [f"{d('02-02') + timedelta(days=n):%m-%d} 06:45" for n in range(1, 14)]
    count = briefing.counted_text(1)
    said = [text for who, _, text in home.sent if who == M1]
    assert (
        settling.NOTHING_DUE_TEXT in said and sum(count in text for text in said if text.startswith(DAY)) == 1
    )  # the same number only once
    home.w.close()


@pytest.mark.parametrize("proposal", ["none", "waits", "damaged"])
def test_an_empty_morning_does_not_say_nothing_while_a_proposal_waits(tmp_path: Path, proposal: str) -> None:
    home = Home(World(tmp_path, greeted=False))
    home.thinking = OFF._replace(is_on=False)
    home.restart()
    for parent in (M1, M2):
        home.say("Hilfe", "02-02 12:00", parent)
    home.through("02-02 12:15", "02-06 23:45")
    home.sent.clear()
    feast = plan("Kinderfest", target_on=d("04-28"), steps=(step("Gäste einladen", due_on=d("04-03")),))
    number = memory.propose(home.w.conn, feast, created_by=M1, private=False, health=False, now=home.now)
    if proposal != "none":  # else this parent has not seen it
        memory.set_marker(home.w.conn, f"shown-{M1}-{number}", "2027-02-06")
    if proposal == "damaged":  # it must not cost the briefing
        home.w.conn.execute("PRAGMA ignore_check_constraints = ON")
        home.w.conn.execute("UPDATE plan SET target_on = 'kaputt' WHERE entry_id = ?", (number,))
    home.through("02-07 06:30", "02-07 12:00")
    # without its name: else the same list would come every morning
    expected = settling.NO_DATE_TEXT if proposal == "waits" else settling.NOTHING_DUE_TEXT
    assert [text for who, _, text in home.sent if who == M1] == [expected]
    assert [text for who, _, text in home.sent if who == M2] == [settling.NOTHING_DUE_TEXT]  # has not seen it
    home.w.close()


# ---- the questions of the mornings (rows 9 to 13) ----------------------------------------------------------------


def test_one_question_a_day_each_twice_and_only_about_what_is_there(home: Home) -> None:
    add(home.w, person("Mika"))
    home.past_the_first_day(M1)
    home.through("02-02 06:45", "02-16 12:00")
    asked = [(when[:5], area) for _, when, text in home.sent for area in settling._AREAS.values() if area in text]
    # no institution and no animal is known, so nobody is asked about them; none on a Sunday, nor on the
    # Monday after a weekly briefing, when moss asks whether it was useful
    names = [settling._AREAS[topic] for topic in ("birthdays", "shopping", "household", "dates")]
    days = ("02-02", "02-03", "02-04", "02-05", "02-06", "02-09", "02-10", "02-11")
    assert asked == list(zip(days, [*names, *names], strict=True))


def test_the_last_question_comes_on_day_13_and_none_about_who_if_there_is_only_one(home: Home) -> None:
    home.past_the_first_day(M1)
    home.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M2,))
    assert WHO not in home.morning("02-12")
    home.conn.execute("UPDATE member SET active = 1 WHERE id = ?", (M2,))
    number = todo(home.w, "Kerzen", "02-13", **MINE)
    morning = home.morning("02-13")
    assert (
        f"\n• Kerzen, Plan Kerzen, du ({number})" in morning and WHO in morning.splitlines()[-1]
    )  # below everything else


def test_another_question_in_the_briefing_goes_first(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    home.past_the_first_day(M1)
    number = todo(home.w, "Handwerker anrufen", "03-01", **MINE)
    keep.set_wait(home.conn, M1, number, d("02-02"), "Rückruf", int(at("02-01 12:00").timestamp()))
    first = home.morning("02-02")
    assert "Rückruf" in first and WHO not in first
    with monkeypatch.context() as m:
        m.setattr(visits, "question", lambda *args: "Gibt es einen Folgetermin?")
        assert WHO not in home.morning("02-03")
    assert home.states().keys() == set(settling._FIRST_DAY)
    assert WHO in home.morning("02-04")


def test_an_answer_counts_after_a_restart_and_a_question_only_once_it_is_out(home: Home) -> None:
    home.past_the_first_day(M1)

    def fail(member: int, text: str) -> None:
        raise NotSent

    home.before = fail
    home.go("02-02 06:45")
    assert "birthdays" not in home.states()
    home.before = lambda member, text: None
    assert "Geburtstage" in home.morning("02-02", clock="07:00")
    home.restart()
    receipt.begin(home.now)
    chat_plans._states.clear()
    assert home.say("ich", "02-02 16:00") == "Danke, notiert: Geburtstage und Geschenke, meistens du."
    assert home.states()["birthdays"] == [1, "answered", "me"]
    assert "Geburtstage" not in home.morning("02-03")


def test_skipping_is_for_good(home: Home) -> None:
    home.past_the_first_day(M1)
    home.morning("02-02")
    assert home.say("Überspringen", "02-02 08:00") == settling.SKIPPED_TEXT
    home.through("02-03 06:45", "02-14 12:00")
    assert not any("Geburtstage" in text for _, when, text in home.sent if when > "02-03")


# ---- short answers, and what the other parent sees (rows 14, 16 and 20) ------------------------------------------


@pytest.mark.parametrize(
    ("said", "who"),
    [("Ich", "me"), ("Jonas", "other"), ("die andere", "other"), ("beide", "both"), ("mal so, mal so", "turns")],
)
def test_a_short_answer_only_while_the_question_is_open(home: Home, said: str, who: str) -> None:
    for member, name in ((M1, "Anna"), (M2, "Jonas")):
        number = add(home.w, Fact("person", f"{name} Muster", role="parent"))
        home.conn.execute("INSERT INTO person_member VALUES (?, ?)", (number, member))
    home.past_the_first_day(M1, M2)
    without = home.say(said, "02-02 06:00")
    assert without == cli_text.UNKNOWN_TEXT
    home.go("02-02 06:45")
    settling._settle(home.conn, M2, "birthdays", home.now, "skipped")
    assert home.say(said, "02-02 09:00", member=M2) == without
    assert "Danke, notiert" in home.say(said, "02-02 09:00")
    assert home.states()["birthdays"] == [1, "answered", who]
    assert home.say(said, "02-02 09:01") == without
    seen = home.say("Was weißt du?", member=M2) + home.morning("02-03", M2)
    assert "meistens" not in seen.replace("meistens um", "")


def test_the_time_is_no_answer_without_its_question(home: Home) -> None:
    assert home.say("um 7", "02-02 09:00") == cli_text.UNKNOWN_TEXT
    assert home.states() == {}


def test_back_never_reaches_behind_a_new_setting_and_names_the_way(home: Home) -> None:
    for said, way in (
        ("ich", "Geburtstage: beide"),
        ("Briefing um 8", "Briefing um 06:45"),
        ("Mitzählen ja", "Mitzählen nein"),
    ):
        number = todo(home.w, "Kerzen kaufen", "02-05", **MINE)
        assert "erledigt" in home.say(f"erledigt {number}", "02-02 09:00")
        home.ask("birthdays", "02-02 09:01")
        home.say(said, "02-02 09:02")
        assert home.say("zurück") == cli_text.NOT_BACK_TEXT + cli_text.CHANGE_TEXT.format(how=way)
        assert home.say(way).startswith(("Danke", "Gut, "))
        found = memory.find_step(home.conn, M1, number)
        assert found is not None and found[2].status == "done"


# ---- the last question of moss counts, and what must not go to Claude --------------------------------------------


def test_a_short_answer_is_for_the_last_question_of_moss(fresh: Callable[[], Home]) -> None:
    """Whatever moss has asked or sent since, also if it is over by now: as if no question of these weeks were open."""
    order = "Erinnere mich morgen um 15 Uhr an das Paket"

    def reply(topic: settling.Topic, is_open: bool, asked: str, said: str, later: str) -> str:
        home = fresh()
        home.ask(topic)
        if not is_open:
            settling._settle(home.conn, M1, topic, home.now)
        home.say(asked, "02-02 08:00")
        found = home.say(said, f"02-02 {later}")
        assert home.states()[topic][1] == ("open" if is_open else "answered"), (asked, later)
        assert rows(home.conn, "briefing_time") == []
        assert home.conn.execute("SELECT max(agreed_at) FROM settling").fetchone() == (None,)
        return found

    flows: tuple[tuple[settling.Topic, str, str], ...] = (
        ("time", "Erinnere mich morgen an den Zahnarzt", "um 9"),
        ("time", "verschiebe", "8"),
        ("birthdays", "Fragen", "beide"),
        ("birthdays", "plane Fest", "beide"),
        ("counts", order, "ja"),
        ("counts", "Kopf leeren: Turnbeutel, Geschenk", "nein"),
    )
    for flow, later in itertools.product(flows, ("08:01", "08:15")):
        found = [reply(flow[0], is_open, *flow[1:], later) for is_open in (True, False)]
        assert found[0] == found[1], (flow, later)
    home = fresh()
    home.ask("time")
    home.say(order.replace("morgen um 15", "heute um 9"), "02-02 08:00")
    home.say("ja")
    home.go("02-02 08:01")  # the briefing is out, only the reminder is to come
    home.ask("time", "02-02 08:05")
    home.go("02-02 09:00")
    assert "Paket" in home.sent[-1][2]
    home.restart()
    assert home.say("um 10", "02-02 09:01") == cli_text.UNKNOWN_TEXT


def test_a_question_waits_for_a_day_if_something_else_is_open(home: Home) -> None:
    home.past_the_first_day(M1)
    for name in ("Kerzen kaufen", "Kerzen anzünden"):
        todo(home.w, name, "02-09", **MINE)
    assert "beide" in home.say("Kerzen erledigt", "02-02 06:40")
    assert WHO not in home.morning("02-02")
    home.say("Erinnere mich morgen an den Zahnarzt", "02-03 06:40")
    assert WHO not in home.morning("02-03")
    assert WHO in home.morning("02-04")


def test_what_is_on_their_mind_never_goes_to_claude(fresh: Callable[[], Home]) -> None:
    claude = Claude()

    def told(*said: tuple[int, str]) -> str:
        """The last reply. The number: minutes after the question."""
        home = fresh()
        home.ask("head", "02-01 20:00")
        for minutes, text in said:
            home.now = int(at("02-01 20:00").timestamp()) + minutes * 60
            reply = home.say(text, claude=claude)
        assert claude.calls == [], said
        return reply

    boss, new = "Streit mit der Chefin klären", "Soll ich das Neue festhalten?"
    long = f"Turnbeutel flicken, {boss}, Geschenk suchen"
    for minutes in (25, 11, 8 * 60):
        assert "„Geschenk suchen“" in told((minutes, long))
    said = told((1, "Turnbeutel"), (2, boss), (3, "Müll rausbringen"))
    assert said.startswith(
        "Das ist alles neu für mich: „Turnbeutel“, „Streit mit der Chefin klären“, „Müll rausbringen“"
    )
    assert new in told((1, "Turnbeutel"), (2, "ja"), (3, boss))
    assert new in told((1, "Turnbeutel"), (2, "nein"), (3, boss))
    assert "Kopf leeren: …" in told((5, f"{boss}, wie lange noch?"))
    for typo in ("Kopf lehren", "Kpf leeren"):
        said = told((11, f"{typo}: {boss}"))
        assert f"„{boss}“" in said and typo not in said
    assert "Wann soll ich" in told((5, "Erinnere mich an die Kündigung"))
    for nothing in ("Gute Nacht", "Überspringn", "Kopf lehren"):
        assert new not in told((5, nothing))
    assert told((5, "weiß nicht")).startswith(settling.SKIPPED_TEXT)
    fresh().say(boss, "02-01 23:00", claude=claude)  # without the question: as always
    assert claude.reads == 1


def test_an_answer_that_does_not_fit_gets_the_question_again(home: Home) -> None:
    claude = Claude()
    fits = {
        "time": {
            "halb sieben": "06:30",
            "viertel nach 7": "07:15",
            "7 Uhr 30": "07:30",
            "so um 7": "07:00",
            "passt": "06:45",
        },
        "birthdays": {"mal ich, mal er": "", "wir": "ihr beide", "ich leider immer alles allein": "meistens du"},
        "counts": {"von mir aus": "", "ok": "Mitzählen ja"},
    }
    wrong = {
        "time": "lieber abends",
        "birthdays": "meistens die Oma, weil Jonas nie daran denkt",
        "counts": "Was zählst du genau?",
    }
    for topic, forms in fits.items():
        for said, answer in forms.items():
            home.ask(topic)
            home.conn.execute("DELETE FROM briefing_time")
            assert answer in home.say(said, "02-02 08:00", claude=claude), said
        for said in (wrong[topic], "👍" if topic != "counts" else "klar"):
            home.ask(topic)
            home.conn.execute("DELETE FROM briefing_time")
            again = home.say(said, "02-02 08:00", claude=claude)
            assert again == settling.AGAIN_TEXT.format(question=settling._text(home.conn, M1, topic, home.now)), said
        for said, state in (("egal", "skipped"), ("weiß nicht", "skipped"), ("später", "open")):
            home.ask(topic)
            home.say(said, "02-02 08:00", claude=claude)
            assert home.states()[topic][1] == state
    assert claude.calls == []
    assert settling.COUNTS_TEXT in home.morning("02-03")  # it was put off, so it comes first
    home.say("Der Trockner ist kaputt, wir brauchen dringend einen neuen vor dem Urlaub", "02-03 08:00", claude=claude)
    assert claude.reads == 1 and home.conn.execute("SELECT max(agreed_at) FROM settling").fetchone() == (None,)


def test_the_name_of_the_other_parent_is_enough(tmp_path: Path) -> None:
    home = Home(World(tmp_path, greeted=False))
    home.say("Hallo", "02-01 20:00")
    for said in ("Anna Muster", "ja", "Jonas Muster", "ja", "Schluss"):
        home.say(said)
    home.ask("birthdays")
    assert "Sag: ich, Jonas, beide" in home.say("Papa", "02-02 08:00")
    assert home.say("Jonas macht das") == "Danke, notiert: Geburtstage und Geschenke, meistens Jonas."
    home.w.close()


def test_a_question_is_open_until_the_next_morning_briefing(home: Home) -> None:
    home.ask("time", "02-01 20:10")
    assert "um 07:00 Uhr" in home.say("um 7", "02-02 06:30")
    home.ask("time", "02-01 20:10")
    assert "Wann soll dein" in home.morning("02-02", clock="07:00")  # before the areas
    home.say("Überspringen")
    assert "Geburtstage" in home.morning("02-03", clock="07:00")
    late = late_knew(home.now)
    assert home.say("ich", "02-04 00:10", knew=late) == cli_text.UNKNOWN_TEXT  # Signal had it before the question
    assert "meistens du" in home.say("ich", "02-04 06:59")
    home.morning("02-04", clock="07:00")
    home.morning("02-05", clock="07:00")
    home.go("02-07 07:00")  # a Sunday without a question
    assert home.say("ich", "02-07 08:00") == cli_text.UNKNOWN_TEXT


def late_knew(asked_at: int) -> late.Knew:
    return late.Knew(asked_at, lambda at: at, lambda number: None)


# ---- the sums of the pilot (rows 22 to 24) -----------------------------------------------------------------------


def answers(reason: str) -> Callable[..., brain.Understanding]:
    return lambda text, now, *_: brain.Understanding(brain.NoReminder(), now, reason)


def test_the_sums_are_for_both_and_only_with_both(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    def talk() -> None:
        home.say("Erinnere mich morgen um 15 Uhr an das Paket", "02-02 10:00")
        for reason in ("asked", "health", "net", "limit"):
            with monkeypatch.context() as m:
                m.setattr(brain, "understand", answers(reason))
                home.say("Blubb", "02-02 10:01")
        with monkeypatch.context() as m:
            offer = brain.Understanding(brain.Ask("time", "Paket"), at("02-02 10:02"), "asked")
            m.setattr(brain, "understand", lambda *args: offer)
            home.say("Blubb", "02-02 10:02")

    talk()
    settling.begin(home.conn, M2, 0)
    home.conn.execute("UPDATE settling SET agreed_at = ? WHERE member_id = ?", (home.now, M1))
    talk()
    assert home.counts() == {}
    home.now -= 600
    home.agree()
    talk()
    # health and what Claude has not understood either are the same: nobody
    assert home.counts() == {"code": 1, "claude": 1, "nobody": 2, "down": 2, "asked": 1}
    assert rows(home.conn, "pilot_count")[0][0] == "2027-05"


def test_a_needless_question_and_what_was_taken_back(home: Home) -> None:
    home.now = int(at("02-02 10:00").timestamp())
    home.agree()
    first, second = (todo(home.w, name, "02-05", **MINE) for name in ("Kerzen kaufen", "Kekse kaufen"))
    options = [Option("done", step_id=first), Option("done", step_id=second)]
    for picked in ("2", "1"):
        assert chat.confirm.ask_choice(home.conn, M1, options, home.now)
        home.say(picked)
    home.say("zurück")
    assert home.counts() == {"code": 3, "asked_needless": 1, "taken_back": 1}


def test_what_claude_costs_and_a_slow_answer(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    clock, used = [at("02-02 10:00")], {"input_tokens": 0, "output_tokens": 0}
    home.now = int(clock[0].timestamp())
    home.agree()

    class Door:
        def stats(self) -> dict[str, int]:
            return dict(used)

    class Channel:
        def send(self, msg: Outbound) -> None: ...

    engine = brain.Engine(Door(), False, brain.Health(lambda: 0.0, lambda line: None), lambda: clock[0])  # type: ignore[arg-type]
    monkeypatch.setattr(entry, "wall_clock", lambda: clock[0])
    tick, respond = entry.connect(home.conn, Channel(), engine, "cli", None)  # type: ignore[arg-type]

    def understand(text: str, now: Any, *rest: object) -> brain.Understanding:
        clock[0] += timedelta(seconds=11 if text == "langsam" else 10)
        used["input_tokens"] += 100
        used["output_tokens"] += 7
        return brain.Understanding(brain.NoReminder(), now, "asked")

    monkeypatch.setattr(brain, "understand", understand)
    for text in ("langsam", "schnell"):
        respond(auth.Member(M1, "parent"), Inbound(SENDERS[M1], text))
    used["input_tokens"] += 1000  # the outlook of the week
    tick()
    tick()
    assert home.counts() == {"nobody": 2, "slow": 1, "tokens_in": 1200, "tokens_out": 14}


def test_a_lost_answer_leaves_no_beginning_and_a_sum_is_no_change(home: Home) -> None:
    home.now = int(at("02-02 10:00").timestamp())
    home.agree()
    spoken = late.Spoken(home.conn, home.now)
    assert spoken.begin(M1, 1, home.now, home.now)
    home.say("Hilfe")
    assert home.counts() == {"code": 1}
    spoken.lost(M1, home.now, home.now, may_repeat=True)
    owed = late.owed(home.conn, M1)
    assert owed is not None and late.AGAIN in owed.text(at("02-02 10:01"))
    home.conn.execute("DELETE FROM settling")
    home.now += 60
    assert spoken.begin(M1, 2, home.now, home.now)
    settling.begin(home.conn, M1, home.now)
    settling._put(home.conn, M1, "head", home.now)
    spoken.lost(M1, home.now, home.now, may_repeat=True)
    assert home.begun() is None and home.states() == {}


def test_after_eight_weeks_the_sums_are_gone_and_no_backup_had_them(home: Home) -> None:
    home.now = int(at("02-02 10:00").timestamp())
    home.agree()
    home.conn.execute("UPDATE settling SET agreed_at = agreed_at - 999999 WHERE member_id = ?", (M1,))
    home.say("Hilfe")
    with backup._opened(backup.image_of(home.w.path)) as copy:
        assert rows(copy, "pilot_count") == [] and len(rows(copy, "settling")) == 2
    home.go("03-29 23:45")  # eight weeks after the second yes, by the day on which it was
    home.say("Hilfe")
    assert [week for week, _, _ in rows(home.conn, "pilot_count")] == ["2027-05", "2027-13"]
    home.go("03-30 11:15")
    assert home.counts() == {}
    pilot.add(home.conn, home.now, "code")
    assert home.counts() == {}


def test_what_counts_as_asked_back_and_in_which_week(home: Home) -> None:
    home.now = int(at("02-02 10:00").timestamp())
    home.agree()
    for name in ("Kerzen kaufen", "Kerzen anzünden"):
        todo(home.w, name, "02-09", **MINE)
    for n, text in enumerate(("verschiebe", "verschiebe 2", "Erinnere mich an den Zahnarzt", "Kerzen erledigt"), 1):
        home.say(text)
        assert home.counts() == {"code": n, "asked": n}, text
    assert "wartet noch" in home.say("erledigt", "02-02 10:01")  # the choice, and moss does not ask again
    home.say("Fragen")
    family = [home.say("Überspringen") for _ in range(6)]  # what moss asks by itself
    assert any("Wann wird bei euch" in reply for reply in family)
    home.say("Erinnere mich morgen um 15 Uhr an das Paket")
    assert home.counts() == {"code": 13, "asked": 4}
    home.say("Hilfe", "02-08 00:30")
    assert ("2027-06", "code", 1) in rows(home.conn, "pilot_count")
    home.conn.execute("UPDATE settling SET agreed_at = ?", (home.now + 9,))  # the clock was wrong
    pilot.add(home.conn, home.now, "nobody")
    assert "nobody" not in home.counts()
    pilot.end(home.conn, home.now)
    assert home.counts() == {}


def test_after_two_weeks_only_the_days_are_left(home: Home) -> None:
    home.ask("birthdays", "02-02 06:45")
    home.say("Mitzählen ja", "02-02 09:00")
    before = rows(home.conn, "settling")
    settling.forget_times(home.conn, int(at("02-14 23:59").timestamp()))
    assert rows(home.conn, "settling") == before
    home.go("02-15 00:00")
    days = {int(at(f"{day} 00:00").timestamp()) for day in ("02-01", "02-02")}
    kept = home.conn.execute(
        "SELECT begun_at FROM settling UNION SELECT agreed_at FROM settling WHERE agreed_at IS NOT NULL "
        "UNION SELECT asked_at FROM settling_question"
    )
    assert {at for (at,) in kept} <= days


def test_the_yes_to_counting_must_be_clear_and_a_no_ends_it_at_any_time(home: Home) -> None:
    home.ask("counts", "02-02 09:00")
    agreed = "SELECT agreed_at FROM settling WHERE member_id = ?"
    assert home.say("ok", "02-02 09:02") == settling.COUNTS_UNSURE_TEXT
    assert home.conn.execute(agreed, (M1,)).fetchone() == (None,)
    assert home.say("ja") == settling.COUNTS_YES_TEXT
    assert home.conn.execute(agreed, (M1,)).fetchone() == (home.now,)
    assert home.say("Mitzählen ja", "02-20 09:00", member=M2) == settling.COUNTS_BEGIN_TEXT
    first = home.now
    home.say("Mitzählen ja", "02-21 09:00", member=M2)  # no new eight weeks
    assert home.conn.execute(agreed, (M2,)).fetchone() == (first,)
    assert home.counts() == {"code": 2}
    assert home.say("Mitzählen nein") == settling.COUNTS_NO_TEXT
    assert home.counts() == {} and home.conn.execute(agreed, (M1,)).fetchone() == (None,)
