"""Part W9-1: the first two weeks. The rows are those of the plan; each was seen red once with its fault built in.

Anna is M1 and Jonas is M2. 2027: 1 February is a Monday, 7 and 14 February are Sundays.
"""

import sqlite3
from collections.abc import Callable, Iterator
from datetime import time, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World
from memory_world import person, rhythm
from test_agenda import MINE, add, at, d, todo
from test_keep import rows, v12_store
from test_notify import DAY, Live

from moss import __main__ as entry
from moss import (
    agenda,
    auth,
    backup,
    brain,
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
WHO = "Antworte: ich, der andere, beide oder wechselnd."
SENDERS = {M1: Sender("cli", "local"), M2: Sender("cli", "other")}


class Home(Live):
    """Both parents, with briefings and a chat."""

    @property
    def conn(self) -> sqlite3.Connection:
        return self.w.conn

    def say(self, text: str, when: str | None = None, member: int = M1, **more: Any) -> str:
        if when is not None:
            self.now = int(at(when).timestamp())
        clock = at("02-01 00:00").fromtimestamp(self.now, scheduler.TZ)
        [reply] = chat.respond(self.conn, member, Inbound(SENDERS[member], text), clock, **more)
        return reply.text

    def morning(self, day: str, member: int = M1, clock: str = "06:45") -> str:
        """What this parent gets in the round at that time."""
        before = len(self.sent)
        self.go(f"{day} {clock}")
        return "\n".join(text for who, _, text in self.sent[before:] if who == member)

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
    assert everything() == before | {name: [] for name in NEW_TABLES}  # so nobody has begun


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
    todo(home.w, "Kerzen", "02-03", yes=at("02-03 06:30"), owner="both")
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
    told_late = [[item.text for item in agenda.daily(home.conn, m, d("02-20"), last_daily=d("02-03"))] for m in (M1, M2)]
    assert ["Kerzen" in found for found in told_late] == [True, False]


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


def test_what_lapsed_in_the_night_and_who_reads_of_a_journey_go_by_the_same_time(home: Home) -> None:
    home.set_time(M2, "09:00", "02-02 12:00")
    now = int(at("02-03 08:00").timestamp())
    home.conn.execute("INSERT INTO pending VALUES (?, 'Kerzen', ?, ?, NULL)", (M2, now + 9999, now - 9999))
    home.through("02-03 08:00", "02-03 09:00")
    assert [(when, text.startswith(DAY)) for who, when, text in home.sent if who == M2] == [("02-03 09:00", True)]
    home.set_time(M2, "06:00", "02-03 12:00")
    home.go("02-04 06:00")  # the briefing of Jonas is out, so he reads of it tomorrow
    said = home.say("Ich bin heute bis Samstag weg", "02-04 06:30")
    assert "ab Fr 05.02." in f"{said} {home.say('ja')}"


# ---- the first day -----------------------------------------------------------------------------------------------


def test_the_first_day_in_its_order(tmp_path: Path) -> None:
    home = Home(World(tmp_path, greeted=False))
    first = home.say("Hallo", "02-01 20:00")
    assert first.startswith(cli_text.WELCOME_TEXT) and "zurück" in first and "Pause" in first
    assert first.endswith(cli_text.QUESTION_TEXTS["self"])
    for _ in range(6):  # the family round alone, one question after the other
        assert settling.HEAD_TEXT not in home.say("Überspringen")
    assert home.say("Überspringen").endswith(f"\n{settling.HEAD_TEXT}")
    asked = home.say("Turnbeutel für Mika, Geschenk", engine=no_claude(home))  # without the two words in front
    assert "Turnbeutel für Mika" in asked and settling.TIME_TEXT[:20] not in asked
    kept = home.say("ja")
    assert "Festgehalten" in kept and kept.endswith(settling.TIME_TEXT.format(time="06:45"))
    assert [one.text for one in keep.thoughts(home.conn, M1)] == ["Turnbeutel für Mika", "Geschenk"]
    assert keep.thoughts(home.conn, M2) == ()
    for wrong in ("um 18", "5:59", "11:01 Uhr"):
        assert home.say(wrong) == settling.NO_SUCH_TIME_TEXT
    assert home.say("um 7") == f"Gut, dein Morgenbriefing kommt ab morgen um 07:00 Uhr.\n{settling.COUNTS_TEXT}"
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


def no_claude(home: Home) -> brain.Engine:
    """An access that must not be used."""

    class Door:
        def ask(self, *args: object, **more: object) -> object:
            raise AssertionError("asked Claude")

    health = brain.Health(lambda: 0.0, lambda line: None)
    return brain.Engine(Door(), True, health, lambda: at("02-01 20:00"), assigns=True)  # type: ignore[arg-type]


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
    home.go("02-01 06:45", "02-02 06:45")
    assert home.begun() is None and [text[:5] for _, _, text in home.sent] == ["Hallo"] * 2
    home.say("Hilfe", "02-02 12:00")
    home.sent.clear()
    home.through("02-02 12:15", "02-16 12:00")
    assert home.to(M2, DAY) == []
    assert home.to(M1, DAY) == [f"{d('02-02') + timedelta(days=n):%m-%d} 06:45" for n in range(1, 14)]
    assert home.sent[-1][2] == settling.NOTHING_DUE_TEXT
    home.w.close()


# ---- the questions of the mornings (rows 9 to 13) ----------------------------------------------------------------


def test_one_question_a_day_each_twice_and_only_about_what_is_there(home: Home) -> None:
    add(home.w, person("Mika"))
    home.past_the_first_day(M1)
    home.through("02-02 06:45", "02-16 12:00")
    asked = [(when[:5], area) for _, when, text in home.sent for area in settling._AREAS.values() if area in text]
    # no institution and no animal is known, so nobody is asked about them; none on a Sunday
    names = [settling._AREAS[topic] for topic in ("birthdays", "shopping", "household", "dates")]
    days = ("02-02", "02-03", "02-04", "02-05", "02-06", "02-08", "02-09", "02-10")
    assert asked == list(zip(days, [*names, *names], strict=True))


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


def test_back_never_reaches_behind_a_new_setting(home: Home) -> None:
    home.past_the_first_day(M1)
    number = todo(home.w, "Kerzen kaufen", "02-05", **MINE)
    home.morning("02-02")
    home.say(f"erledigt {number}", "02-02 09:00")
    home.say("ich", "02-02 09:01")
    assert home.say("zurück", "02-02 09:02") == cli_text.NOT_BACK_TEXT
    found = memory.find_step(home.conn, M1, number)
    assert found is not None and found[2].status == "done"


# ---- the sums of the pilot (rows 22 to 24) -----------------------------------------------------------------------


def answers(reason: str) -> Callable[..., brain.Understanding]:
    return lambda text, now, engine, family: brain.Understanding(brain.NoReminder(), now, reason)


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
    home.say("Hilfe")
    with backup._opened(backup.image_of(home.w.path)) as copy:
        assert rows(copy, "pilot_count") == [] and len(rows(copy, "settling")) == 2
    home.go("03-30 10:45")
    assert home.counts() == {"code": 1}
    home.go("03-30 11:15")
    assert home.counts() == {}
    pilot.add(home.conn, home.now, "code")
    assert home.counts() == {}


def test_the_yes_to_counting_must_be_clear(home: Home) -> None:
    settling.begin(home.conn, M1, int(at("02-02 09:00").timestamp()))
    settling._put(home.conn, M1, "counts", int(at("02-02 09:00").timestamp()))
    receipt.begin(int(at("02-02 08:00").timestamp()))
    home.go("02-02 09:01")
    receipt.note_text(M1, receipt.LastText("rhythm", home.now))
    agreed = "SELECT agreed_at FROM settling"
    assert home.say("ja", "02-02 09:02") == settling.COUNTS_UNSURE_TEXT
    assert home.say("ok") != settling.COUNTS_YES_TEXT
    assert home.conn.execute(agreed).fetchone() == (None,)
    assert home.say("Mitzählen ja") == settling.COUNTS_YES_TEXT
    assert home.conn.execute(agreed).fetchone() == (home.now,)
