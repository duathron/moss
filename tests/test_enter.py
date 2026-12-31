"""Part W12-1: a parent tells moss an appointment, says yes, and moss enters it in the calendar of both.

Through the real entries: the chat with the real door to Claude (its transport keeps what would leave), the command of
the calendar, both briefings. Google is a made-up connection, as in `test_google`. The family has told moss no name.
Now is Friday, 15 January 2027, 9:00.
"""

import json
import sqlite3
import urllib.parse
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2
from local_world import Home, Small
from test_calendar import on, whole
from test_google import HOUR, KEYS, REFRESH, Google, Reply
from test_local import events, small, sunday  # noqa: F401 - `small` is a fixture

from moss import calendar, chat_enter, feedback, google, protocol, protocol_file, settling, store
from moss.scheduler import TZ

OWNER = "Trage für den 14. Februar, den Folgetermin bei Doktor Müller für 10:00 Uhr ein"
OWNER_ASKED = (
    "So, 14.02., 10:00: Folgetermin bei Doktor Müller.\nDas ist ein Sonntag, stimmt der Tag?\n" + chat_enter.ASK_TEXT
)
FAMILY = "moss-kalender"  # belongs to the moss account
WRITE = "1//schreiben-geheim"


class Shared(Google):
    """Google with one calendar of the moss account and one that is only shared with it, and with the chat before it."""

    role = "owner"
    loses = 0  # so many answers to a new event get lost, but the event is there
    refuses = 0  # the status of a new event
    never = "-"  # an event with this in its title is never taken
    on_write: Any = None  # called with each new event

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.home = Home(self.conn)
        self.now = self.home.now
        self.events = {FAMILY: [], "oma": []}
        self.new: list[dict[str, Any]] = []
        self.put(google.ENTER_KEY_FILE, {"refresh_token": WRITE})

    def reply(self, host: str, path: str) -> Reply:
        method, body = self.sent
        if host == google.AUTH_HOST and self.keys is Google.keys:
            token = self.asked[-1][3]["refresh_token"][0]
            assert token in (REFRESH, WRITE)
            return Reply(200, KEYS | ({"scope": google.ENTER_SCOPE, "access_token": "w"} if token == WRITE else {}))
        if self.api is None and path.endswith("/calendarList"):
            items = [{"id": one, "summary": one, "accessRole": self.role if one == FAMILY else "reader"}
                     for one in self.events]  # fmt: skip
            return Reply(200, {"kind": "calendar#calendarList", "items": items})
        parts = path.split("/")
        if host == google.API_HOST and (method == "POST" or len(parts) == 7):
            assert self.asked[-1][4]["Authorization"] == "Bearer w" and urllib.parse.unquote(parts[4]) == FAMILY
            return self._write(body) if method == "POST" else self._look(parts[6])
        assert host == google.AUTH_HOST or self.asked[-1][4]["Authorization"] == f"Bearer {HOUR}"
        return super().reply(host, path)

    def _write(self, body: bytes | None) -> Reply:
        if self.refuses:
            return Reply(self.refuses)
        event = json.loads(body or b"")
        if self.never in event["summary"]:
            return Reply(400)
        if self.on_write is not None:
            self.on_write()
        assert event["id"] not in [one["id"] for one in self.new]
        self.new.append(event)
        self.events[FAMILY].append(event | {"status": "confirmed", "organizer": {"self": True}})
        if self.loses:
            self.loses -= 1
            raise OSError
        return Reply(200, {"id": event["id"]})

    def _look(self, event_id: str) -> Reply:
        return Reply(200, {"id": event_id}) if event_id in [one["id"] for one in self.new] else Reply(404)

    def serve(self) -> str:
        """One run of the service."""
        self.now = self.home.now
        return self.run("--read")[1]

    def set_up(self) -> None:
        assert self.run("--allow", "1", "--for", "both")[0] == 0
        assert self.run("--write", "1")[1].endswith("Gut, moss trägt hier ein.\n")
        assert self.run("--read")[0] == 0
        self.asked.clear()

    def wrote(self) -> list[str]:
        return [one["summary"] for one in self.new]


@pytest.fixture
def google_(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Iterator[Shared]:
    made = Shared(tmp_path, monkeypatch, capsys)
    yield made
    made.w.close()


@pytest.fixture
def world(google_: Shared) -> Shared:
    google_.set_up()
    google_.is_read_often = True
    return google_


def in_briefings(world: Shared, title: str, *when: str) -> list[int]:
    """How often each parent reads it, at each of these times."""
    return [text.count(title) for at in when for text in world.briefing(at).values()]


# ---- from the sentence to both briefings -------------------------------------------------------------------------


def test_the_sentence_of_the_owner_goes_all_the_way(world: Shared) -> None:
    home, title = world.home, "Folgetermin bei Doktor Müller"
    assert OWNER_ASKED in home(OWNER)
    world.serve()
    assert (world.titles(), world.wrote()) == ([], [])  # only asked
    assert "in etwa zwei Minuten. Ich erinnere euch beide im Briefing für die Woche und am Morgen." in home("ja")
    assert world.w.path.with_name(chat_enter.FLAG).exists()  # `moss-calendar.path` waits for it
    # before Google has it: once for each parent, on the Sunday before and in the morning
    sunday_, morning = "2027-02-07 18:00", "2027-02-14 06:45"
    assert in_briefings(world, title, sunday_) == [1, 1]
    assert "Eintragen: 1 neu im Kalender 1\nKalender 1: 1 Termine\n" in world.serve()
    [event] = world.new
    number = event.pop("id")
    assert event == {
        "summary": title,
        "start": {"dateTime": "2027-02-14T10:00:00+01:00", "timeZone": "Europe/Berlin"},
        "end": {"dateTime": "2027-02-14T11:00:00+01:00", "timeZone": "Europe/Berlin"},
    }
    assert number.startswith("moss") and "7351" not in number
    world.serve()  # and nothing is entered twice, neither there nor here
    assert world.wrote() == [title] == world.titles()
    assert in_briefings(world, title, morning) == [1, 1]
    assert "steht schon im Kalender" in home(OWNER)
    world.events[FAMILY] = []  # a parent has deleted it in Google: that counts
    world.serve()
    assert world.titles() == [] and len(world.new) == 1
    assert not home.out.sent


def test_what_begins_early_is_told_the_evening_before_it_matters(world: Shared) -> None:
    """For every appointment, also for one that moss has not entered."""
    world.events[FAMILY] = [on("Waldtag", "2027-02-10", "08:59"), on("Friseur", "2027-02-10", "09:00")]
    world.serve()
    world.home("Trag Kinderarzt am 10.2. um 8 Uhr ein")
    world.home("ja")
    for text in world.briefing("2027-02-09 06:45").values():
        assert "\n\nMorgen früh\n• 08:00 Kinderarzt\n• 08:59 Waldtag\n" in f"{text}\n" and "Friseur" not in text


@pytest.mark.parametrize("is_marked", [True, False])
def test_the_words_of_a_health_appointment_never_reach_claude(
    world: Shared,
    small: Small,  # noqa: F811
    is_marked: bool,
) -> None:
    """Only the small model knows here that it is about health. It is asked once: after a start without it the mark in
    the store holds, while it waits and when it was read back. Without the mark the very same words do leave."""
    home = world.home
    small.ill = ("Lichtblick",) if is_marked else ()
    home.start(small)
    home("Trag Lichtblick am 26.1. um 10 Uhr ein")
    assert chat_enter.DONE_TEXT in home("ja")
    home.start(None)
    assert home("Erzähl mir etwas über Lichtblick") and home.out.has("Lichtblick") is not is_marked
    home("Trag Waldtag am 27.1. um 10 Uhr ein")
    home("ja")
    world.serve()
    assert world.wrote() == ["Lichtblick", "Waldtag"]
    home.start(None)
    home.out.sent.clear()
    said = sunday(home)
    assert "Lichtblick" in said
    assert home.out.has("Waldtag") and home.out.has("Lichtblick") is not is_marked


# ---- the truth about Google --------------------------------------------------------------------------------------


def test_a_lost_answer_makes_no_second_entry(world: Shared) -> None:
    world.home("Trag Zahnarzt am 10.2. um 10 Uhr ein")
    world.home("ja")
    world.loses = 1
    assert "0 neu im Kalender 1, 1 warten. Google ist nicht erreichbar" in world.serve()
    assert world.titles() == ["Zahnarzt"]
    assert "Eintragen: 1 neu" in world.serve()
    assert world.wrote() == ["Zahnarzt"] == world.titles()


def test_what_google_does_not_take_waits_and_is_told_once(world: Shared) -> None:
    world.home("Trag Zahnarzt am 10.2. um 10 Uhr ein", me=M2)
    world.home("ja", me=M2)
    world.refuses = 403
    out = world.serve()
    assert "1 warten. Google antwortet beim Eintragen mit Status 403." in out and "Zahnarzt" not in out
    late = "Noch nicht in Google: Mi, 10.02., 10:00: Zahnarzt."
    said = world.briefing("2027-01-16 06:45")
    assert late in said[M2] and "Noch nicht" not in said[M1]
    assert late not in world.briefing("2027-01-17 06:45")[M2]
    world.refuses = 0
    world.serve()
    assert world.wrote() == ["Zahnarzt"]


def test_a_calendar_that_is_not_ours_is_refused_also_later(google_: Shared) -> None:
    world = google_
    for number in ("1", "2"):
        world.run("--allow", number, "--for", "both" if number == "2" else str(M1))
        code, out = world.run("--write", number)  # 1 is only for one parent, 2 belongs to somebody else
        assert code == 4 and calendar.NOT_ALLOWED_TEXT in out
    assert store.target_calendar(world.conn) is None
    world.set_up()
    world.home("Trag Zahnarzt am 10.2. um 10 Uhr ein")
    world.home("ja")
    world.role = "writer"
    assert f"1 warten. {calendar.NOT_ALLOWED_TEXT}" in world.serve()
    assert (world.wrote(), store.target_problem(world.conn)) == ([], "refused")
    world.home("Trag Friseur am 11.2. um 10 Uhr ein")
    said = world.home("ja")
    assert chat_enter.WAITS_TEXT in said and "zwei Minuten" not in said
    world.role = "owner"
    world.serve()
    assert (world.wrote(), store.target_problem(world.conn)) == (["Zahnarzt", "Friseur"], None)


def test_one_that_google_never_takes_does_not_keep_the_others_back(world: Shared) -> None:
    for n in range(4):
        world.home(f"Trag {'Zoo' if n == 3 else f'Kunstwort {n}'} am 1{n}.2. um 10 Uhr ein")
        world.home("ja")
    world.never = "Kunstwort"
    world.serve()
    assert world.wrote() == []
    world.serve()
    assert world.wrote() == ["Zoo"]


def test_a_yes_while_the_service_runs_leaves_with_the_same_run(world: Shared) -> None:
    """Also one that comes while the first ones are entered for the second time."""
    left = ["Friseur", "Kino"]

    def yes() -> None:
        if left:
            world.home(f"Trag {left.pop(0)} am 11.2. um 1{len(left)} Uhr ein")
            world.home("ja")

    world.home("Trag Zahnarzt am 10.2. um 10 Uhr ein")
    world.home("ja")
    world.on_write = yes
    world.serve()
    assert world.wrote() == ["Zahnarzt", "Friseur", "Kino"] and store.waiting_entries(world.conn) == ()


def test_an_appointment_beyond_the_reading_stays_and_is_entered_once(world: Shared) -> None:
    order = "Trag Hochzeit am 2.6.2029 um 14 Uhr ein"
    world.home(order)
    world.home("ja")
    world.serve()
    world.home.now += timedelta(days=1)
    world.events[FAMILY] = []  # Google sends only what lies in the time that is asked for
    world.serve()
    assert world.titles() == ["Hochzeit"] == world.wrote()
    assert "steht schon im Kalender" in world.home(order)


def test_two_yeses_to_the_same_enter_it_once(world: Shared) -> None:
    for text in ("Trag Friseur am 10.2. um 10 Uhr ein", "ja"):
        said = [world.home(text, me=who) for who in (M1, M2)]
    assert "steht inzwischen schon da" in said[1]
    world.serve()
    assert world.wrote() == ["Friseur"] == world.titles()


def test_reading_goes_on_without_the_login_for_writing(world: Shared) -> None:
    world.home("Trag Zahnarzt am 10.2. um 10 Uhr ein")
    world.home("ja")
    (world.folder / google.ENTER_KEY_FILE).rename(world.folder / "away")
    world.events[FAMILY] = [on("Waldtag", "2027-02-11")]
    out = world.serve()
    assert "nicht bei Google angemeldet. Bitte --login-write." in out and "Kalender 1: 1 Termine" in out
    assert world.titles() == ["Zahnarzt", "Waldtag"] and store.target_problem(world.conn) == "login"


def test_only_two_calls_are_made_with_the_login_for_writing(world: Shared) -> None:
    world.home("Trag Zahnarzt am 10.2. ganztägig ein")
    world.home("ja")
    world.serve()
    path = f"/calendar/v3/calendars/{FAMILY}/events"
    calls = [(one[0], one[2]) for one in world.asked if one[4].get("Authorization") == "Bearer w"]
    assert calls == [("GET", f"{path}/{world.new[0]['id']}"), ("POST", path)]
    assert (world.new[0]["start"], world.new[0]["end"]) == ({"date": "2027-02-10"}, {"date": "2027-02-11"})


# ---- what does not go in -----------------------------------------------------------------------------------------


def test_what_is_only_for_one_parent_stays_out_and_becomes_a_reminder(world: Shared) -> None:
    for text in ("Mein Mann heißt Jonas", "ja"):
        world.home(text)
    for text in (
        "Trag den Friseur am 10.2. um 10 Uhr ein, nur für mich",
        "privat: Trag den Friseur am 10.2. um 10 Uhr ein",
        "Trag den Friseur am 10.2. um 10 Uhr in meinen privaten Kalender ein",
        "Trag Geschenk für Jonas abholen am 10.2. um 10 Uhr ein",
        "Trag Laufschuhe für Jonas zum Geburtstag am 10.2. um 10 Uhr ein",
        "Trag Termin Massage für Jonas zum Geburtstag am 10.2. um 10 Uhr ein",
        "Trag die Überraschungsparty für Jonas am 10.2. um 10 Uhr ein",
    ):
        said = world.home(text)
        assert chat_enter.ONLY_SHARED_TEXT in said and "am Di, 09.02.2027 um 18:00 Uhr" in said, text
        assert "erinner" in world.home("ja"), text
    # said with the order it holds after a question, and it can be said below the question for the yes
    for texts in (
        ("Trag den Friseur ein, nur für mich", "am 11.2."),
        ("Trag den Friseur nur bei mir ein", "am 13.2."),
        ("Trag Friseur am 14.2. ein", "um 10, nur für mich"),
        ("Trag Friseur am 12.2. um 9 ein", "nur für mich"),
    ):
        assert chat_enter.ONLY_SHARED_TEXT in [world.home(text) for text in texts][-1], texts
        world.home("ja")
    world.serve()
    assert (world.wrote(), world.titles(), len(world.w.reminders())) == ([], [], 11)
    assert {row[0] for row in world.w.reminders()} == {M1}
    assert chat_enter.ASK_TEXT in world.home("Trag Zahnarzt für Jonas am 9.2. um 10 Uhr ein")
    world.home("Trag den Friseur am 10.2. um 10 Uhr ein", after=11)  # null control
    world.home("ja")
    world.serve()
    assert world.wrote() == ["Friseur"]


def test_where_writing_is_not_set_up_moss_says_so_and_offers_a_reminder(google_: Shared) -> None:
    home = google_.home
    for text in (OWNER, "Kinderarzt Mittwoch 9 Uhr"):
        said = home(text)
        assert chat_enter.NOT_SET_UP_TEXT in said and "erinnern?" in said, text
    assert "Gut, ich erinnere dich am Di, 19.01.2027 um 18:00 Uhr" in home("ja")
    assert (google_.titles(), store.waiting_entries(google_.conn)) == ([], ())


# ---- what moss understands ---------------------------------------------------------------------------------------

ORDERS = {
    OWNER: "So, 14.02., 10:00: Folgetermin bei Doktor Müller.",
    "Trag bitte am 3.3. um 14 Uhr Ergotherapie für Karla ein": "Mi, 03.03., 14:00: Ergotherapie für Karla.",
    "trag mal zahnarzt freitag 9 uhr in den kalender ein": "Fr, 22.01., 09:00: Zahnarzt.",
    "Schreib den Schwimmkurs am Montag um 17 Uhr in den Kalender": "Mo, 18.01., 17:00: Schwimmkurs.",
    "Neuer Termin: Schornsteinfeger, Dienstag 8 bis 10 Uhr": "Di, 19.01., 08:00 bis 10:00: Schornsteinfeger.",
    "Termin: Friseur, Freitag, 9 Uhr": "Fr, 22.01., 09:00: Friseur.",
    "Trag Yoga morgen Abend um 7 ein": "Sa, 16.01., 19:00: Yoga.",
    "Trag Handwerker um 10 vor 8 am 9.2. ein": "Di, 09.02., 07:50: Handwerker.",
    "Trag den Friseur am Freitag um 16 Uhr ein": "Welcher Tag: Fr 15.01. oder Fr 22.01.?",
    "Trag für den 14. Februar 2026 den Zahnarzt um 10 Uhr ein": chat_enter.OVER_TEXT,
    "Trag Mittagessen am 3.2. um halb eins ein": "Mi, 03.02., 12:30: Mittagessen.",
    "Trag Friseur am 3.2. um viertel vor eins ein": "Mi, 03.02., 12:45: Friseur.",
    "Trag Taxi am 3.2. um halb eins nachts ein": "Mi, 03.02., 00:30: Taxi.",
    "Trag Friseur am 3.2. um 14.30 ein": "Mi, 03.02., 14:30: Friseur.",
    "Trag den Zahnarzt ein, am 3.2. um 15 Uhr": "Mi, 03.02., 15:00: Zahnarzt.",
    "Trag ein Elterngespräch am 3.2. um 15 Uhr ein": "Mi, 03.02., 15:00: Elterngespräch.",
    "Trag in den Kalender Zahnarzt am 3.2. um 15 Uhr ein": "Mi, 03.02., 15:00: Zahnarzt.",
    "Zahnarzt Mika 3.2. 15 Uhr bitte in den Kalender": "Mi, 03.02., 15:00: Zahnarzt Mika.",
    "Leg bitte einen Termin am 3.2. um 15 Uhr an: Zahnarzt": "Mi, 03.02., 15:00: Zahnarzt.",
    "Trag Zahnarzt am 3.2. um 15 Uhr in Google ein": "Mi, 03.02., 15:00: Zahnarzt.",
    "Trag Turnen am 3.2. um 15 Uhr für 2 Stunden ein": "Mi, 03.02., 15:00 bis 17:00: Turnen.",
    "Trag İpek am Mİttwoch, den 3. FebruaR um 15 Uhr ein": "Mi, 03.02., 15:00: İpek.",
    "Schreib bitte in den Kalender: Turnen am 3.2. um 15 Uhr": "Mi, 03.02., 15:00: Turnen.",
    "Eintragen bitte: Turnen 3.2. 15 Uhr, dauert 1,5 Stunden": "Mi, 03.02., 15:00 bis 16:30: Turnen.",
    "Trag am 14.2. um 10 Uhr Zahnarzt und am 15.2. um 11 Uhr Friseur ein": chat_enter.ONE_BY_ONE_TEXT,
}
NEWS = {
    "Mika hat am 14.2. um 10 Uhr einen Termin beim Kinderarzt": "So, 14.02., 10:00: Mika: Termin beim Kinderarzt.",
    "Kinderarzt Freitag 9 Uhr": "Fr, 22.01., 09:00: Kinderarzt.",
    "Am 14. Februar um 10 Uhr ist der Folgetermin bei Doktor Müller": "10:00: Folgetermin bei Doktor Müller.",
    "Termin bei Dr. Weiß am Mittwoch um 15 Uhr": "Mi, 20.01., 15:00: Termin bei Dr. Weiß.",
    "Karla muss am 17.2. um 9 zum Augenarzt": "Mi, 17.02., 09:00: Karla: Augenarzt.",
}


def test_orders_and_news_become_a_proposal_and_nothing_leaves(world: Shared) -> None:
    for text, starts in (ORDERS | NEWS).items():
        said = world.home(text, after=11)  # so long no yes counts for the one before
        is_asked = starts[-1] == "." and starts not in (chat_enter.OVER_TEXT, chat_enter.ONE_BY_ONE_TEXT)
        assert starts in said and (chat_enter.ASK_TEXT in said) is is_asked, (text, said)
    assert world.titles() == []
    assert not world.home.out.sent
    assert world.home("Der Kuchen fürs Fest liegt schon im Schrank") and world.home.out.sent  # the door can be seen


# What moss has made of these before this part. A sentence taken over by it would be a loss.
AS_BEFORE = {
    "Erinnere mich am 14. Februar um 10 Uhr an den Zahnarzt": "„den Zahnarzt“ erinnern?",
    "Papiermüll jeden Mittwoch": "jeden Mittwoch, zuerst am 20.01.2027",
    "Lösch den Zahnarzttermin am 14.2. um 10 Uhr": "klingt nach Gesundheit",
    "Vereinbare einen Zahnarzttermin am 14.2. um 10 Uhr": "klingt nach Gesundheit",
    "Mach am Freitag um 18 Uhr die Heizung an": "Da komme ich nicht mit.",
    "Neuer Termin nötig": "Da komme ich nicht mit.",
    "Such den Zahnarzttermin in den Kalender": "klingt nach Gesundheit",
    "Trag die Hausarztpraxis Muster ein": "Eure Praxis heißt „Muster“.",
    "Trag Ben als Kind ein": "Ben ist euer Kind.",
    "Kopf leeren: Turnbeutel, Zahnarzt am 14.2. eintragen": "Das ist alles neu für mich",
    "Merk dir: Zahnarzt am 14.2. um 10 Uhr eintragen": "daran denke ich beim Planen",
    "plane Zahnarzt am 14.2.: Termin eintragen": "„Zahnarzt“, So 14.02.",
    "Jonas soll den Zahnarzt am 14.2. eintragen": "klingt nach Gesundheit",
    "Trag Brot am Freitag auf die Einkaufsliste ein": "Da komme ich nicht mit.",
    "Trag die Nummer von Oma ein": "Mir schreiben könnt bisher nur ihr Eltern.",
    "Trag ein, dass Mika keine Nüsse verträgt": "klingt nach Gesundheit",
    "Was steht am Freitag an?": "Am Fr 22.01. steht bei mir nichts.",
    "Ich war am Montag um 9 beim Zahnarzt": "klingt nach Gesundheit",
    "Mika hat um 10 Uhr Fiebersaft bekommen": "klingt nach Gesundheit",
    "Ruf bitte am Freitag um 9 Uhr den Kinderarzt an": "klingt nach Gesundheit",
    "Der Kinderarzt hat Freitag ab 9 Uhr zu": "klingt nach Gesundheit",
    "Am 14.2. um 10 Uhr gehen wir nicht zum Zahnarzt": "klingt nach Gesundheit",
    "Merk dir: Der Kinderarzt hat freitags bis 12 Uhr auf": "daran denke ich beim Planen",
    "kontrolle beim kinderarzt in 3 wochen": "„kontrolle beim kinderarzt“",
    "Trag ein: Tante Paula hat am 3. Mai Geburtstag": "Am 3. Mai: Soll ich da mitdenken?",
    "Sommerfest am 27.2.: Salat machen, Decke suchen": "Am 27. Februar: Soll ich da mitdenken?",
    "Mika hat am 3. Mai Geburtstag": "Am 3. Mai: Soll ich da mitdenken?",
}


def test_what_was_understood_before_is_understood_as_before(world: Shared) -> None:
    for text, says in AS_BEFORE.items():
        said = world.home(text, after=11)
        assert says in said and "in euren Kalender" not in said, (text, said)


def test_an_order_is_one_also_while_moss_asks_what_is_on_their_mind(world: Shared) -> None:
    """In the first days moss asks for it."""
    world.conn.execute("UPDATE settling SET begun_at = ?", (world.home.ts,))
    settling._put(world.conn, M1, "head", world.home.ts)
    assert "Soll ich das Neue festhalten?" in world.home("Zahnarzt anrufen")
    assert OWNER_ASKED in world.home(OWNER)
    assert not world.home.out.sent


def test_an_appointment_is_one_also_while_moss_asks_for_a_name(world: Shared) -> None:
    home = world.home
    assert "Wie heißt du?" in home("Fragen")
    for text, says in {
        "Kinderarzt Mittwoch 9 Uhr": "Mi, 20.01., 09:00: Kinderarzt.",
        "Karla hat am 26.1. um 8 einen Termin beim Augenarzt": "Di, 26.01., 08:00: Karla: Termin beim Augenarzt.",
        "Folgetermin beim Kinderarzt am 14. Februar um 10": "So, 14.02., 10:00: Folgetermin beim Kinderarzt.",
    }.items():
        assert says in home(text) and chat_enter.DONE_TEXT in home("ja"), text
    assert "nicht sicher, was davon der Name ist" in home("Kinderarzt Mittwoch")  # no time: as before
    assert "Du heißt Anna Muster." in home("Ich heiße Anna Muster")  # the question is still open
    assert not home.out.sent


def test_a_name_stands_there_as_the_family_writes_it(world: Shared) -> None:
    for text in ("Unser Kind heißt Mika", "ja"):
        world.home(text)
    assert "Zahnarzt für Mika." in world.home("trag zahnarzt für mika am 3.2. um 15 uhr ein")
    assert "Zahnarzt für lena." in world.home("trag zahnarzt für lena am 3.2. um 16 uhr ein")  # nobody it knows


def test_moss_asks_for_what_is_missing(world: Shared) -> None:
    home = world.home
    assert "An welchem Tag" in home("Trag den Zahnarzttermin ein")
    assert chat_enter.WHAT_TIME_TEXT in home("am 9.2.")
    assert "Di, 09.02., 15:00: Zahnarzttermin." in home("um 3")
    assert "Di, 09.02., 11:00: Zahnarzttermin." in home("nein, um 11")
    home("ja")
    assert chat_enter.WHAT_TIME_TEXT in home("Trag den Kita-Ausflug am 9.2. ein")
    assert "Di, 09.02., ganztägig: Kita-Ausflug." in home("ganztägig")
    home("nein")
    assert "An welchem Tag" in home("Trag den Elternabend ein")
    for answer, clock in (("viertel nach 9", "09:15"), ("14.30", "14:30"), ("keine Uhrzeit", "ganztägig")):
        home("Trag Yoga am 9.2. ein", after=11)
        assert f"Di, 09.02., {clock}: Yoga." in home(answer), answer
    home("Trag Yoga am 9.2. ein", after=11)
    assert home("vormittags").startswith("Eingetragen ist nichts.\n")
    assert "Eingetragen" not in home("vormittags")  # it is told once
    assert world.rows() == [("2027-02-09", None, "11:00", "Zahnarzttermin")]


def test_moss_promises_only_the_briefings_that_still_come(world: Shared) -> None:
    home = world.home
    for day, says in (("heute um 15", None), ("morgen um 15", "beide am Morgen."), ("am 18.1. um 15", "die Woche und")):
        home(f"Trag Friseur {day} Uhr ein")
        said = home("ja")
        assert ("Ich erinnere" in said) == (says is not None) and (says or "Minuten.") in said, (day, said)


def test_one_line_says_what_is_beside_it(world: Shared) -> None:
    world.events["oma"] = [on("Chor", "2027-02-10", "10:30")]
    assert world.run("--allow", "2", "--for", str(M1))[0] == 0
    world.events[FAMILY] = [on("Waldtag", "2027-02-11", "10:00"), whole("Ferien", "2027-02-10", "2027-02-12")]
    world.serve()
    said = {who: world.home("Trag Friseur am 10.2. um 10 Uhr ein", me=who) for who in (M1, M2)}
    assert "Um 10:30 steht da schon „Chor“." in said[M1]
    assert "Chor" not in said[M2] and "steht da schon" not in said[M2]  # it is not for him
    for clock, is_beside in (("um 11", False), ("um 9", False), ("um 9 bis 10:30", True)):
        said_ = world.home(f"Trag Friseur am 11.2. {clock} ein")
        assert ("„Waldtag“" in said_) is is_beside, clock


def test_zurueck_says_where_it_can_be_taken_back(world: Shared) -> None:
    world.home("Trag Friseur am 10.2. um 10 Uhr ein")
    world.home("ja")
    assert "selbst im Google Kalender" in world.home("zurück")


def test_the_protocol_has_no_title(world: Shared) -> None:
    home = world.home
    home("Protokoll an")
    for text in (
        "Trag Quastenflosser am 14.2. ein",
        "um 10",
        "ja",
        "Trag Quastenflosser am 15.2. um 9 Uhr ein",
        "nein",
    ):
        home(text)
    home("Der Kuchen fürs Fest liegt schon im Schrank")
    said = home("Protokoll")
    assert "Quastenflosser" not in said and "ausgelassen" in said
    assert "Der Kuchen fürs Fest" in said  # null control


# ---- beside `Feedback: …` (part W12-2) ----------------------------------------------------------------------------


@pytest.fixture
def filed(world: Shared) -> Shared:
    for kept in (feedback._last, feedback._offered, protocol._left_out):
        kept.clear()
    return world


def feedback_there(world: Shared) -> list[tuple[str, bool]]:
    now = int(world.home.now.timestamp())
    return [(one.text, one.is_confidential) for one in reversed(protocol_file.feedback_of(world.conn, M1, now))]


def test_feedback_leaves_the_question_about_an_appointment_open(filed: Shared) -> None:
    home, asked = filed.home, "So, 14.02., 10:00: Quastenflosser.\n" + chat_enter.ASK_TEXT
    for order, answer in (
        ("Trag Quastenflosser am 14.2. ein", "um 10"),
        ("Trag Quastenflosser in den Kalender ein", "am 14.2. um 10"),
    ):
        home(order)
        assert home("Feedback: du fragst zu viel").startswith(feedback.NOTED_TEXT)
        assert home(answer) == asked
    # in doubt moss asks nothing of its own beside it, and a "ja" is for the appointment only
    home("Trag Quastenflosser am 14.2. ein")
    assert home("Feedback geht nicht") == feedback.UNSURE_ALONE_TEXT
    assert home("um 10") == asked
    assert home("Feedback geht nicht") == feedback.UNSURE_ALONE_TEXT
    assert chat_enter.DONE_TEXT in home("ja")
    assert [text for text, _ in feedback_there(filed)] == ["du fragst zu viel"] * 2


def test_no_word_of_an_appointment_gets_beside_the_feedback(filed: Shared, small: Small) -> None:  # noqa: F811
    home, asks = filed.home, "davor dazulegen?"
    small.ill = ("Lichtblick",)
    home.start(small)
    for number, talk in enumerate(
        (
            ("Trag Quastenflosser am 14.2. ein",),
            ("Trag Quastenflosser am 14.2. um 10 Uhr ein", "nein"),
            ("Trag Lichtblick am 14.2. um 10 Uhr ein", "ja"),
            ("Trag Quastenflosser am 14.2. um 10 Uhr ein, nur für mich",),
            ("Trag das Geschenk für Jonas am 14.2. um 10 Uhr ein",),
        )
    ):
        home(talk[0], after=20)
        for text in talk[1:]:
            home(text)
        assert asks not in home("Feedback: das hast du nicht verstanden"), talk
        assert len(feedback_there(filed)) == number + 1
    path = protocol_file.feedback_path_of(filed.w.path)
    assert not any(word in path.read_bytes() for word in (b"Quasten", b"Lichtblick", b"Geschenk", b"14.2"))
    # null control: what moss has not read as an appointment is a message like any other
    home("Kletterhalle wäre dann wohl am 14.2. um 10", after=20)
    home("nein")
    assert asks in home("Feedback: das hast du nicht verstanden")
    # days later, without the model: the mark in the store still counts, and only for that title
    home.start(None)
    home("Feedback: Lichtblick fehlt im Briefing", after=3 * 24 * 60)
    home("Feedback: Waldtag fehlt im Briefing")
    assert [is_marked for _, is_marked in feedback_there(filed)[-2:]] == [True, False]


# ---- point 8: the reminder the small model has read --------------------------------------------------------------


def test_a_date_with_a_month_does_not_cut_the_reminder_apart(world: Shared, small: Small) -> None:  # noqa: F811
    text = "Bitte erinnere mich an den Folgetermin bei Doktor Müller am 14. Februar um 10 Uhr"
    small.read[text] = ("erinnerung", "am 14. Februar um 10 Uhr", "den Folgetermin bei Doktor Müller")
    world.home.start(small)
    said = world.home(text)
    assert "am So, 14.02.2027 um 10:00 Uhr an „den Folgetermin bei Doktor Müller“ erinnern?" in said, said


# ---- the store ---------------------------------------------------------------------------------------------------


def test_a_store_of_version_21_keeps_what_it_has(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "d" / "m.db"
    path.parent.mkdir(mode=0o700)

    def rows(conn: sqlite3.Connection) -> list[Any]:
        return [conn.execute(f"SELECT * FROM {name}").fetchall() for name in ("gathered", "calendar", "appointment")]  # noqa: S608

    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:21])
        conn = store.open_store(path)
        conn.execute("INSERT INTO member (id, channel, address, role) VALUES (1, 'cli', 'local', 'parent')")
        conn.execute("INSERT INTO gathered VALUES (1, 'thoughts', 5, 'x')")
        store.allow_calendar(conn, 1, "familie", None)
        conn.execute("INSERT INTO appointment (calendar_id, day, title) VALUES (1, '2027-02-10', 'Waldtag')")
        before = rows(conn)
        assert conn.execute("PRAGMA user_version").fetchone() == (21,)
        conn.close()
    conn = store.open_store(path)
    assert rows(conn) == before and conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert store.target_calendar(conn) is None and store.set_target(conn, 1)
    conn.execute("UPDATE gathered SET kind = 'enter'")
    conn.close()


def test_a_waiting_entry_goes_with_its_calendar_and_an_old_one_after_its_time(world: Shared) -> None:
    for text in ("Trag Friseur am 10.2. um 10 Uhr ein", "ja"):
        world.home(text)
    assert "Zahnarzt" not in world.serve() and len(world.new) == 1
    world.home("Trag Zahnarzt am 11.2. um 10 Uhr ein")
    world.home("ja")
    world.home.now = datetime(2027, 1, 15, 10, tzinfo=TZ) + timedelta(days=400)
    world.now = world.home.now
    store.drop_old_entries(world.conn, world.home.ts)
    assert [one.title for one in store.waiting_entries(world.conn)] == ["Zahnarzt"]
    assert world.conn.execute("SELECT count(*) FROM entered").fetchone() == (1,)
    assert "noch auf Google gewartet haben: 1" in world.run("--forget", "1")[1]
    assert store.waiting_entries(world.conn) == () and store.target_calendar(world.conn) is None
