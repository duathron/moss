"""Part W8-1: a sentence in a parent's own words, the one stored thing it is about, and what "erledigt" means alone.

Everything goes through `chat.respond`. Each row has a sentence that is nearly the same and must do something else: that
is its null control. What a sentence changes is compared with all that moss has stored, not with one table.
"""

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World, put_row
from memory_world import active, add, seen
from test_chat_load import calendar

from moss import agenda, briefing, chat, chat_match, chat_plans, keep, memory, receipt, store
from moss.brain import Wish
from moss.channel import Inbound, Sender
from moss.late import Knew
from moss.memory import Content, Fact, Plan, Rhythm, Step, Stock
from moss.scheduler import TZ

ANNA, JONAS = M1, M2
WHO = {ANNA: Sender("cli", "local"), JONAS: Sender("cli", "other")}
EVENING = datetime(2027, 2, 2, 20, 15, tzinfo=TZ)  # a Tuesday
BACK = "Stimmt das nicht? Schreib: zurück"
UNKNOWN = "nicht verstanden"
SENT, PAY, GLOVES, CAR = 1, 2, 3, 4  # reminders


def day(month: int, number: int) -> date:
    return date(2027, month, number)


def ts(on: date, hour: int) -> int:
    return int(datetime.combine(on, time(hour), TZ).timestamp())


class Home:
    """Tuesday evening at family Muster, with many things that are nearly the same."""

    def __init__(self, folder: Path) -> None:
        folder.mkdir(mode=0o700)
        self.w = World(folder)
        self.conn, self.now = self.w.conn, EVENING
        for member, name in ((ANNA, "Anna"), (JONAS, "Jonas")):
            number = add(self.conn, Fact("person", f"{name} Muster", (name,), "parent"), now=self.then)
            assert store.link_person(self.conn, member, number)
            memory.activate(self.conn, ANNA, number, self.then)
        self.put(Fact("person", "Mika Muster", ("Mika",), "child", date(2021, 3, 14)))
        self.put(Fact("person", "Ben Muster", ("Ben",), "child", date(2023, 5, 4)))
        self.put(Fact("person", "Oma Hilde", ("Hilde",), "relative"))
        self.plan(
            "Fasching in der Kita",
            day(2, 5),
            Step("Kostüm für Mika besorgen", day(2, 3), False, "member", ANNA),
            Step("Kuchen für das Buffet backen", day(2, 4), False, "open"),
        )
        self.plan(
            "Kindergeburtstag Mika",
            day(3, 13),
            Step("Turnhalle anfragen", day(2, 8), False, "member", JONAS),
            Step("Einladungen verteilen", day(2, 20), False, "member", ANNA),
            Step("Kuchen bestellen", day(3, 8), False, "open"),
        )
        self.put(Stock("Katzenfutter", 2000, day(1, 20), 100, 3, 3))
        self.bin = self.put(Rhythm("Papiertonne rausstellen", day(1, 6), 2, "week", 1, time(19)))
        put_row(self.conn, SENT, ts(day(2, 2), 17), text="Schuhe für Mika kaufen")
        self.conn.execute("UPDATE reminder SET due_at = done_at")
        self.alarm(PAY, ANNA, "Elternbeitrag überweisen", ts(day(2, 4), 9))
        self.alarm(GLOVES, ANNA, "Handschuhe für Ben kaufen", ts(day(2, 4), 10))
        self.alarm(CAR, JONAS, "Auto zum TÜV bringen", ts(day(2, 3), 8))

    @property
    def then(self) -> int:
        return ts(day(1, 20), 12)

    def put(self, content: Content, **options: Any) -> int:
        return active(self.conn, content, now=self.then, **options)

    def plan(self, title: str, on: date, *steps: Step, **options: Any) -> int:
        return self.put(Plan(title, "occasion", title.split()[0], on, None, True, "person", steps), **options)

    def alarm(self, number: int, member: int, text: str, due: int) -> None:
        self.conn.execute(
            "INSERT INTO reminder (id, member_id, text, due_at) VALUES (?, ?, ?, ?)", (number, member, text, due)
        )

    def step(self, text: str) -> int:
        [(number,)] = self.conn.execute("SELECT id FROM step WHERE text = ?", (text,)).fetchall()
        return number

    def say(self, text: str, who: int = ANNA, knew: Callable[[int], Knew] | None = None) -> str:
        self.now += timedelta(seconds=5)
        more = {} if knew is None else {"knew": knew(int(self.now.timestamp()))}
        said = chat.respond(self.conn, who, Inbound(WHO[who], text), self.now, **more)
        return "\n".join(one.text for one in said)

    def last(self, kind: Any, number: int | None = None) -> None:
        """moss has written this just now."""
        self.now += timedelta(seconds=5)
        receipt.note_text(ANNA, receipt.LastText(kind, int(self.now.timestamp()), number))

    def things(self) -> dict[tuple[str, int], tuple[str, Any]]:
        """All that is stored of the things a sentence can be about, by their names."""
        rows: dict[str, str] = {
            "step": "SELECT id, text, concat_ws(' ', status, due_on, owner, member_id) FROM step",
            "wait": "SELECT w.step_id, s.text, w.until FROM step_wait w JOIN step s ON s.id = w.step_id",
            "reminder": "SELECT id, text, member_id || ' ' || due_at FROM reminder",
            "receipt": "SELECT x.reminder_id, r.text, x.kind FROM receipt x JOIN reminder r ON r.id = x.reminder_id",
            "mark": "SELECT rowid, substr(key, 1, instr(key, '-') - 1), value FROM app_meta "
            "WHERE key LIKE 'stock-%' OR key LIKE 'did-%'",
            "report": "SELECT r.step_id, s.text, r.for_member || ' ' || r.what FROM report r "
            "JOIN step s ON s.id = r.step_id",
            "entry": "SELECT id, kind, status FROM entry",
        }
        return {
            (kind, number): (name, value)
            for kind, sql in rows.items()
            for number, name, value in self.conn.execute(sql).fetchall()
        }

    def changed_by(self, act: Callable[[], str]) -> tuple[str, list[str]]:
        before = self.things()
        said = act()
        after = self.things()
        news = []
        for (kind, number), (name, value) in after.items():
            old = before.pop((kind, number), (name, None))[1]
            if old == value:
                continue
            if kind == "step":
                was, now = old.split(" "), value.split(" ")
                names = {str(ANNA): "Anna", str(JONAS): "Jonas"}
                if was[0] != now[0]:
                    value = now[0]
                elif was[1] != now[1]:
                    value = now[1][5:]
                else:
                    value = f"-> {names[now[3]]}"
            elif kind == "reminder":
                member, due = value.split()
                at = datetime.fromtimestamp(int(due), TZ)
                value = f"new {'Anna' if member == str(ANNA) else 'Jonas'} {at:%m-%d %H:%M}"
            elif kind == "report":
                value = "told " + value.split()[1]
            news.append(f"{name.split()[0]}: {str(value).replace('2027-', '')}")
        return said, sorted([*news, *(f"{name.split()[0]}: gone" for name, _ in before.values())])


@pytest.fixture
def home(tmp_path: Path) -> Any:
    made: list[Home] = []

    def make() -> Home:
        receipt.begin(0)
        made.append(Home(tmp_path / f"h{len(made)}"))
        return made[-1]

    yield make
    for one in made:
        one.w.close()


type Said = tuple[str, list[str], str]  # sentence, what it changes, a part of the answer


def check(make: Callable[[], Home], who: int, *rows: Said) -> None:
    """Every sentence in a home of its own."""
    for text, wanted, part in rows:
        said, changed = (h := make()).changed_by(lambda h=h, text=text: h.say(text, who))  # type: ignore[misc]
        assert changed == wanted, (text, said)
        assert part in said, text
        assert (BACK in said) == bool(changed), text


# ---- 3.2: what each report does to each kind of thing --------------------------------------------------------------

FORMS: dict[str, tuple[Said, Said]] = {
    "done, step": (
        ("Kuchen ist gebacken", ["Kuchen: done"], "Erledigt: "),
        ("Kuchen ist fertig", [], "Was meinst du?"),
    ),
    "done, step of the plan with the same word": (
        ("Kuchen ist bestellt", ["Kuchen: done"], "„Kuchen bestellen“"),
        ("Kuchen ist doch nicht bestellt", [], "„Kuchen bestellen“ bleibt offen"),
    ),
    "done, reminder before its time": (
        ("überwiesen", ["Elternbeitrag: done"], "Die Erinnerung am Do 04.02. entfällt."),
        ("alles überwiesen", [], "Meinst du"),
    ),
    "done, reminder that has gone out": (
        ("Schuhe gekauft", ["Schuhe: done"], "Erledigt: „Schuhe für Mika kaufen“."),
        ("Schuhe umgetauscht", [], "Antworte 1, 2, beide oder keins."),
    ),
    "done, rhythm": (
        ("Müll ist draußen", ["did: 02-03"], "Mi 03.02."),
        ("Müll war gestern draußen", [], "für Mi 03.02. erledigt? ja oder nein"),
    ),
    "done, stock": (
        ("Futter ist bestellt", ["stock: 1-02-02"], "Ist es da, schreib: Futter ist da"),
        ("Futter ist erledigt", [], "1 ist bestellt\n2 ist wieder da"),
    ),
    "got, step": (
        ("Kostüm hab ich", ["Kostüm: done"], "Erledigt: "),
        ("Turnhalle hab ich", [], "erledigt? ja oder nein"),
    ),
    "got, reminder": (
        ("Handschuhe für Ben sind gekauft", ["Handschuhe: done"], "entfällt"),
        ("Handschuhe für Mika sind gekauft", [], "Meinst du „Schuhe für Mika kaufen“?"),
    ),
    "got, stock": (
        ("Katzenfutter gekauft", ["stock: 2-02-02"], "Ich rechne mit der Menge vom letzten Mal."),
        ("Hundefutter gekauft", [], UNKNOWN),
    ),
    "ordered, step to order": (
        ("hab den Kuchen bestellt", ["Kuchen: done"], "„Kuchen bestellen“"),
        ("hab den Kuchen für Samstag bestellt", [], "Meinst du"),
    ),
    "ordered, step to buy": (
        ("Kostüm ist bestellt", ["Kostüm: 02-04"], "Am Do 04.02. frage ich nach."),
        ("Turnhalle ist bestellt", [], "bleibt offen"),
    ),
    "ordered, with the day it comes": (
        ("Kostüm ist bestellt, kommt Freitag", ["Kostüm: 02-05"], "Am Fr 05.02. frage ich nach."),
        ("Kostüm ist bestellt, Größe war falsch", [], "bestellt? Dann frage ich erst am Do 04.02. nach."),
    ),
    "ordered, reminder to buy": (
        ("Schuhe sind bestellt", ["Schuhe: done"], "am Di 09.02. um 17:00 Uhr fragen, ob es da ist? ja oder nein"),
        ("Schuhe werden bestellt", [], "Ist es gemacht, schreib"),
    ),
    "there, step to buy": (
        ("Kostüm ist angekommen", ["Kostüm: done"], "Erledigt: "),
        ("Kostüm kommt morgen", [], "bleibt offen bis Mi 03.02."),
    ),
    "there, stock": (
        ("Futter ist da", ["stock: 2-02-02"], "„Katzenfutter“ ist wieder da."),
        ("Futter ist am Freitag da", [], "ist bestellt"),
    ),
    "there, reminder": (
        ("Schuhe sind da", ["Schuhe: done"], "Erledigt: "),
        ("Oma ist da", [], UNKNOWN),
    ),
    "used up, stock": (
        ("Katzenfutter ist alle", ["stock: 3-02-02"], "Schon bestellt? ja oder nein"),
        ("Katzenfutter ist fast alle", [], "Ist es bestellt, schreib"),
    ),
    "used up, no stock": (
        ("Milch ist alle", [], "„Milch“ steht nicht bei meinen Vorräten. Soll ich dich morgen um 17:00 Uhr"),
        ("wir sind alle müde", [], UNKNOWN),
    ),
    "asked, waits for the answer": (
        ("Turnhalle ist angefragt, warte auf Antwort", ["Turnhalle: 02-09"], "Am Di 09.02. frage ich nach."),
        ("warte auf Antwort", [], UNKNOWN),
    ),
    "later, step": (
        ("verschieb das Kostüm auf Donnerstag", ["Kostüm: 02-04"], "liegt jetzt auf Do 04.02."),
        ("verschieb das Kostüm auf morgen", [], "liegt schon auf Mi 03.02."),
    ),
    "later, reminder": (
        ("Schuhe erst am Samstag", ["Schuhe: later", "Schuhe: new Anna 02-06 17:00"], "am Sa 06.02. um 17:00 Uhr"),
        ("Schuhe kaufe ich Samstag", [], "bleibt offen."),
    ),
    "take, a free step": (
        ("ich mach die Kuchen fürs Buffet", ["Kuchen: -> Anna"], "steht jetzt bei dir."),
        ("ich mach das Kostüm", [], "steht schon bei dir."),
    ),
    "give": (
        ("Jonas macht die Einladungen", ["Einladungen: -> Jonas", "Einladungen: told assigned"], "geht an Jonas."),
        ("Jonas macht die Steuer", [], UNKNOWN),
    ),
    "give, with a verb that is a participle too": (
        ("Einladungen verteilt Jonas", ["Einladungen: -> Jonas", "Einladungen: told assigned"], "geht an Jonas."),
        ("Einladungen hat Jonas verteilt", ["Einladungen: done"], "Erledigt: "),
    ),
    "the other has done his own": (
        (
            "Jonas hat die Halle angefragt",
            ["Turnhalle: done", "Turnhalle: told done"],
            "gemeldet von dir für Jonas. Jonas liest es im nächsten Briefing.",
        ),
        ("Jonas hat wegen der Halle abgesagt", [], "ja oder nein"),
    ),
    "dropped, step": (
        ("Einladungen brauchen wir nicht mehr", [], "streichen? ja oder nein"),
        ("Einladungen brauchen wir noch", [], "bleibt offen bis Sa 20.02."),
    ),
    "dropped, rhythm": (
        ("Papiertonne brauchen wir nicht mehr", [], "1 nur am Mi 03.02. auslassen\n2 ganz vergessen"),
        ("Papiertonne brauchen wir morgen nicht", [], ""),
    ),
    "dropped, stock": (
        ("Katzenfutter brauchen wir nicht mehr", [], "ganz vergessen? Zurückholen kann ich ihn dann nicht."),
        ("wir haben kein Katzenfutter mehr", ["stock: 3-02-02"], "ist aufgebraucht."),
    ),
    "two matters": (
        ("Müll ist draußen und Futter bestellt", ["did: 02-03", "stock: 1-02-02"], "ist bestellt"),
        ("Müll ist draußen, Futter noch nicht bestellt", ["did: 02-03"], "ist bestellt"),
    ),
    "two matters, one is not clear": (
        ("Kostüm und Kuchen sind fertig", ["Kostüm: done"], "Was meinst du?"),
        ("Kostüm und Kuchen sind morgen fertig", [], "bleibt offen"),
    ),
}


@pytest.mark.parametrize("name", FORMS)
def test_a_report_does_what_the_table_says(home: Any, name: str) -> None:
    check(home, ANNA, *FORMS[name])


# ---- 3.3: what is no report ----------------------------------------------------------------------------------------

NO_REPORT: dict[str, tuple[Said, ...]] = {
    "announced": (
        ("Kostüm ist morgen fertig", [], "bleibt offen bis Mi 03.02."),
        ("Einladungen hab ich bis Freitag", [], "bleibt offen"),
        ("Einladungen hab ich bis heute", [], "bleibt offen"),
        ("Kostüm ist heute fertig geworden", ["Kostüm: done"], "Erledigt"),
    ),
    "announced without its own verb": (
        ("morgen sind Einladungen und Kostüm fertig", [], "erledigt? ja oder nein"),
        ("Einladungen verteile ich gleich", [], "bleibt offen"),
        ("Einladungen und Kostüm sind fertig", ["Einladungen: done", "Kostüm: done"], "Erledigt"),
    ),
    "tomorrow's bin": (
        ("morgen früh müll raus", [], "bleibt offen"),
        ("Müll bring ich nachher raus", [], ""),
        ("müll ist raus", ["did: 02-03"], "Erledigt"),
    ),
    "intent": (
        ("ich bestelle Katzenfutter", [], "Ist es bestellt, schreib: Katzenfutter ist bestellt"),
        ("Einladungen muss ich noch verteilen", [], "bleibt offen"),
        ("ich hab Katzenfutter bestellt", ["stock: 1-02-02"], "ist bestellt"),
    ),
    "somebody wanted to": (
        ("Kostüm wollte ich besorgen", [], "Ist es gemacht"),
        ("Kostüm soll besorgt werden", [], "Ist es gemacht"),
        ("Kostüm ist besorgt", ["Kostüm: done"], "Erledigt"),
    ),
    "question": (
        ("ist der müll draußen", [], "Noch offen: „Papiertonne rausstellen“, bis Mi 03.02."),
        ("hat jonas die turnhalle angefragt", [], "Noch offen: "),
        ("der müll ist draußen", ["did: 02-03"], "Erledigt"),
    ),
    "question by its mark": (
        ("Kostüm besorgt?", [], "bei dir, bis Mi 03.02."),
        ("Futter bestellt?", [], "Katzenfutter"),
        ("Kostüm besorgt!", ["Kostüm: done"], "Erledigt"),
    ),
    "denied": (
        ("Kostüm ist noch nicht fertig", [], "bleibt offen"),
        ("Kostüm hab ich vergessen", [], "„Kostüm für Mika besorgen“ bleibt offen"),
        ("Kostüm ist jetzt fertig", ["Kostüm: done"], "Erledigt"),
    ),
    "denied behind the report": (
        ("Kostüm ist fertig. Stimmt gar nicht", [], "erledigt? ja oder nein"),
        ("Schuhe gekauft, aber zu klein", [], "Meinst du"),
        ("Kostüm ist fertig. Danke", ["Kostüm: done"], "Erledigt"),
    ),
    "a part of it": (
        ("Kostüm ist halb fertig", [], "bleibt offen"),
        ("ein paar Einladungen sind verteilt", [], "bleibt offen"),
        ("alle Einladungen sind verteilt", ["Einladungen: done"], "Erledigt"),
    ),
    "a wish": (
        ("Kostüm sollte fertig sein", [], "bleibt offen"),
        ("wenn das Kostüm da ist, nähen wir", [], "bleibt offen"),
        ("das Kostüm ist da, danke", ["Kostüm: done"], "Erledigt"),
    ),
    "a wish about two": (
        ("wenn Schuhe und Kostüm da sind, feiern wir", [], "bleibt offen"),
        ("hätte ich Schuhe und Kostüm besorgt", [], "bleibt offen"),
        ("Schuhe und Kostüm sind da", ["Kostüm: done", "Schuhe: done"], "Erledigt"),
    ),
    "hearsay": (
        ("ich glaub das Kostüm ist fertig", [], "Ist "),
        ("Jonas sagt, das Kostüm ist fertig", [], "erledigt? ja oder nein"),
        ("Jonas hat das Kostüm besorgt", ["Kostüm: done"], "Erledigt"),
    ),
    "hearsay behind it": (
        ("Kostüm ist fertig, glaub ich", [], "erledigt? ja oder nein"),
        ("Kostüm ist fertig, sagt Jonas", [], "erledigt? ja oder nein"),
        ("Kostüm ist fertig, bitte abhaken", ["Kostüm: done"], "Erledigt"),
    ),
    "it is there, but is it done": (
        ("Mika hat neue Schuhe", [], ""),
        ("Einladungen sind da", [], "bleibt offen"),
        ("Einladungen sind verteilt", ["Einladungen: done"], "Erledigt"),
    ),
    "a story": (
        ("Kostüm ist fertig.\nDie Kita schreibt noch etwas.", [], ""),
        ("Kostüm ist fertig " + "und wir freuen uns sehr " * 5, [], ""),
        ("Kostüm ist fertig", ["Kostüm: done"], "Erledigt"),
    ),
    "a reminder and other commands": (
        ("Erinnere mich morgen um 8 Uhr an die gekauften Schuhe", [], "Richtig?"),
        ("merke dir: Schuhe sind gekauft", [], ""),
        ("Schuhe sind gekauft", ["Schuhe: done"], "Erledigt"),
    ),
}


@pytest.mark.parametrize("name", NO_REPORT)
def test_what_is_no_report_changes_nothing(home: Any, name: str) -> None:
    """The third one of each row is a report: without it a moss that never acts would pass."""
    *silent, report = NO_REPORT[name]
    for text, _, part in silent:
        before = (h := home()).things()
        said = h.say(text)
        # "merke dir" proposes an entry; nothing else may differ
        assert {k: v for k, v in h.things().items() if k in before} == before, text
        assert part in said, (text, said)
        assert "Erledigt:" not in said
    check(home, ANNA, report)


# ---- the one rule for a tick: the sentence has to say that it is done ------------------------------------------------


def alarms(*texts: str) -> Callable[[Home], None]:
    return lambda h: [h.alarm(20 + n, ANNA, text, ts(day(2, 5), 9)) for n, text in enumerate(texts)] and None


def evening_at_school(h: Home) -> None:
    alarms("Elternabend-Zettel unterschreiben")(h)
    calendar(h.w, ("02-04", None, "19:30", "Elternabend"))


ASKS = "erledigt? ja oder nein"
ALONE = "noch einmal allein: „{}“"
RULE: dict[str, tuple[Callable[[Home], None], tuple[Said, ...]]] = {
    "who stands before hat has done it": (
        alarms("Klempner anrufen", "Kita absagen", "Trainer schreiben"),
        (
            ("der Klempner hat angerufen", [], ASKS),
            ("die Kita hat Jonas abgesagt", [], ASKS),  # it can be both
            ("Trainer hat geschrieben", [], ASKS),
            ("hab den Klempner angerufen", ["Klempner: done"], "Erledigt"),
            ("Jonas hat den Klempner angerufen", ["Klempner: done"], "Erledigt"),
            ("den Klempner hat Jonas angerufen", ["Klempner: done"], "Erledigt"),
            ("Klempner ist angerufen", ["Klempner: done"], "Erledigt"),
        ),
    ),
    "it is ready, and still has to be fetched": (
        alarms("Brille abholen", "Stiefel vom Schuster holen"),
        (
            ("Brille ist da", [], ASKS),
            ("Brille ist fertig", [], ASKS),
            ("Stiefel sind fertig", [], ASKS),
            ("Brille ist abgeholt", ["Brille: done"], "Erledigt"),
            ("Stiefel hab ich", ["Stiefel: done"], "Erledigt"),
            ("Schuhe sind da", ["Schuhe: done"], "Erledigt"),  # they were to be bought
        ),
    ),
    "somebody is going to": (
        alarms("Pizza bestellen"),
        (
            ("Mika bestellt die Pizza", [], ASKS),
            ("Pizza bestellt Oma", [], ASKS),
            ("Oma hat die Pizza bestellt", ["Pizza: done"], "Erledigt"),
            ("Pizza bestellt", ["Pizza: done"], "Erledigt"),
            ("Pizza für Mika bestellt", [], "Meinst du"),
        ),
    ),
    "raus and fertig belong to what somebody does now": (
        alarms("Papiertonne rausstellen", "Suppe kochen", "Brot backen"),
        (
            ("ich bring den Müll raus", [], "Ist es gemacht, schreib: Müll erledigt"),
            ("den Müll bring ich raus", [], "Ist es gemacht, schreib: Müll erledigt"),
            ("den Abfall bring ich raus", [], "Ist es gemacht, schreib: Abfall erledigt"),
            ("bring den Müll raus", [], "Ist es gemacht, schreib"),
            ("wir stellen den Müll raus", [], ASKS),
            ("ich back das Brot fertig", [], "Ist es gemacht, schreib"),
            ("wir backen das Brot fertig", [], "Ist es gemacht, schreib"),
            ("der Müll geht raus", [], ASKS),
            ("ich koch die Suppe fertig", [], ASKS),
            ("ich hab den Müll raus", ["Papiertonne: done", "did: 02-03"], "Erledigt"),
            ("Müll ist raus", ["Papiertonne: done", "did: 02-03"], "Erledigt"),
            ("Suppe ist fertig", ["Suppe: done"], "Erledigt"),
            ("Suppe kochen fertig", ["Suppe: done"], "Erledigt"),
            ("wir haben Brot backen fertig", ["Brot: done"], "Erledigt"),
        ),
    ),
    "an appointment has the same name": (
        evening_at_school,
        (
            ("Elternabend ist erledigt", [], ASKS),
            ("Elternabend-Zettel ist erledigt", ["Elternabend-Zettel: done"], "Erledigt"),
        ),
    ),
    "one cup, and not the stock": (
        lambda h: h.put(Stock("Kaffee", 1000, day(1, 20), 30, 3, 3)) and None,
        (
            ("für mich keinen Kaffee mehr", [], "Ist es bestellt, schreib"),
            ("heute kein Kaffee mehr", [], "Ist es bestellt, schreib"),
            ("mein Kaffee ist leer", [], UNKNOWN),
            ("heute ist der Kaffee leer", [], "aufgebraucht? ja oder nein"),
            ("der Kaffee ist leer", ["stock: 3-02-02"], "ist aufgebraucht."),
        ),
    ),
    "no part of it is lost without a word": (
        lambda h: None,
        (
            ("Kostüm ist besorgt und morgen um 9 ist Friseur", [], ALONE.format("morgen um 9 ist Friseur")),
            ("Kostüm besorgt, Leo hat Fieber", [], ALONE.format("Leo hat Fieber")),
            ("Kostüm ist besorgt und bin morgen weg", [], ALONE.format("bin morgen weg")),
            ("Kostüm ist besorgt und der Ausflugszettel ist rosa", [], ALONE.format("der Ausflugszettel ist rosa")),
            ("Kostüm ist besorgt, danke", ["Kostüm: done"], "„Kostüm für Mika besorgen“.\nStimmt"),
        ),
    ),
    "the word itself, and not one that is nearly it": (
        alarms("Wand streichen"),
        (
            ("Handwerker Küche fällt aus", [], UNKNOWN),  # no "Kuchen"
            ("Kuhcen ist bestellt", ["Kuchen: done"], "„Kuchen bestellen“"),
            ("Wand ist gestrichen", ["Wand: done"], "Erledigt"),
            ("Einladungen sind gestrichen", [], "streichen? ja oder nein"),
            ("Einladungen brauchen wir keine", [], "streichen? ja oder nein"),
        ),
    ),
}


@pytest.mark.parametrize("name", RULE)
def test_a_tick_needs_a_sentence_that_says_it_is_done(home: Any, name: str) -> None:
    before, rows = RULE[name]

    def made() -> Home:
        before(h := home())
        return h

    check(made, ANNA, *rows)


def test_after_the_question_a_no_leaves_the_reminder(home: Any) -> None:
    alarms("Brille abholen")(h := home())
    h.say("Brille ist da")
    assert h.changed_by(lambda: h.say("nein")) == ("Nichts geändert.", [])
    h.say("Brille ist da")
    assert h.changed_by(lambda: h.say("ja"))[1] == ["Brille: done"]


@pytest.mark.parametrize(
    ("answers", "changed", "part"),
    [
        (
            ("erledigt", "ja, ist erledigt", "fertig", "hab ich", "ja hab ich", "ja schon", "ja ist es"),
            ["Brille: done"],
            "Erledigt",
        ),
        (("noch nicht", "nein, noch nicht", "hab ich noch nicht", "ist noch offen"), [], "Nichts geändert."),
        (("erledigt?", "ja noch nicht", "bald fertig"), [], ""),
    ],
    ids=["yes", "no", "neither"],
)
def test_is_it_done_is_answered_in_its_own_words(
    home: Any, answers: tuple[str, ...], changed: list[str], part: str
) -> None:
    for text in answers:
        alarms("Brille abholen")(h := home())
        assert ASKS in h.say("Brille ist da")
        said, news = h.changed_by(lambda h=h, text=text: h.say(text))
        assert news == changed and said.startswith(part), (text, said)
        assert (said == "Nichts geändert.") == (part == "Nichts geändert."), (text, said)


def test_done_is_no_yes_to_another_question_or_after_a_newer_reminder(home: Any) -> None:
    h = home()
    assert "streichen? ja oder nein" in h.say("Einladungen brauchen wir keine")
    assert h.changed_by(lambda: h.say("erledigt"))[1] == []
    assert h.changed_by(lambda: h.say("ja"))[1] == ["Einladungen: dropped"]  # it still waited
    alarms("Brille abholen", "Herd ausschalten")(h := home())
    assert ASKS in h.say("Brille ist da")
    h.now += timedelta(seconds=5)
    h.conn.execute("UPDATE reminder SET outcome = 'sent', done_at = ? WHERE id = 21", (int(h.now.timestamp()),))
    said, changed = h.changed_by(lambda: h.say("erledigt"))
    assert changed == ["Herd: done"] and "Brille" not in said


def test_a_day_is_asked_for_with_a_sentence_that_means_this_very_thing(home: Any) -> None:
    wanted = {"Retoure zur Post bringen": "Retoure", "Termin wegen Schrank und Regal ausmachen": "Regal"}
    for text, word in wanted.items():
        alarms(text, "Herd ausschalten")(h := home())
        said = h.say(f"verschieb {word}")
        assert said.endswith(f"Auf wann? Schreib zum Beispiel: verschieb {word} auf Freitag"), said
        assert f"„{text}“ auf Fr 05.02. um 09:00 Uhr verschieben?" in h.say(said.partition("Beispiel: ")[2])
        assert h.changed_by(lambda h=h: h.say("ja"))[1] == [
            f"{text.split()[0]}: later",
            f"{text.split()[0]}: new Anna 02-05 09:00",
        ]
    # one word would mean both
    alarms("Zelt waschen", "Zelt zurückgeben")(h := home())
    assert h.say("verschieb Zelt waschen").endswith("verschieb Zelt waschen auf Freitag")
    assert h.changed_by(lambda: h.say("verschieb Zelt waschen auf Freitag"))[1] != []


def test_a_step_of_the_other_is_taken_over_and_moved_in_one_receipt(home: Any) -> None:
    h = home()
    number = h.step("Turnhalle anfragen")
    was = h.things()
    said, changed = h.changed_by(lambda: h.say("Turnhalle mach ich morgen"))
    assert said.startswith(
        f"{number} „Turnhalle anfragen“ steht jetzt bei dir und liegt auf Mi 03.02. Jonas liest es im nächsten"
    )
    assert "Turnhalle: told assigned" in changed
    h.say("zurück")
    assert h.things() == was
    # only the day: he reads that, and what has not moved is not told
    said, changed = h.changed_by(lambda: h.say(f"verschiebe {number} auf 16.3."))
    assert said.endswith("Das ist nach „Kindergeburtstag Mika“ (Sa 13.03.). Jonas liest es im nächsten Briefing.")
    part = chat_match.daily(h.conn, JONAS, day(2, 3), ts(day(2, 3), 7))
    assert part is not None and [line.text for line in part.lines] == [
        f"Anna hat {number} „Turnhalle anfragen“ verschoben, auf Di 16.03."
    ]
    assert "Jonas" not in h.say(f"verschiebe {number} auf 16.3.")
    assert "Das ist nach „Kindergeburtstag Mika“" in h.say("verschieb die Turnhalle auf 17.3.")
    assert "Das ist nach" not in h.say("verschieb die Turnhalle auf 10.3.")
    assert "Jonas" not in h.say("verschieb die Einladungen auf 1.3.")  # her own
    said, changed = h.changed_by(lambda: h.say("verschieb die Einladungen auf 1.2.2027"))
    assert ("Auf wann?" in said, changed) == (True, [])  # that day is over


def test_a_parent_says_that_it_is_wrong(home: Any) -> None:
    for text in ("nein, falsch", "ne das stimmt nicht", "nein das stimmt nicht"):
        h = home()
        was = h.things()
        h.say("Kostüm ist besorgt")
        assert h.say(text).startswith("Zurückgenommen.") and h.things() == was, text
        assert h.changed_by(lambda h=h, text=text: h.say(text))[1] == []  # there is nothing left to take back
    h = home()
    assert "bleibt offen" in h.say("Kostüm ist noch nicht besorgt")
    h.say("Kostüm ist besorgt")
    h.say("Müll ist draußen")
    assert h.changed_by(lambda: h.say("Kuchen ist noch nicht gebacken"))[1] == []
    said, changed = h.changed_by(lambda: h.say("Kostüm ist noch nicht besorgt"))
    assert ("ist wieder offen" in said, "Kostüm: open" in changed) == (True, True)


def test_what_is_private_or_a_gift_goes_to_the_other_only_after_a_clear_yes(home: Any) -> None:
    h = home()
    steps = [Step(text, day(2, 20), False, "open") for text in ("Kuchen kaufen", "Kerzen kaufen")]
    h.plan("Überraschung", day(3, 1), *steps, private=True, by=ANNA)
    unknown = [h.say("Jonas macht die Steuer") for _ in range(2)][1]
    for text in ("Jonas macht den Kuchen", "Kuchen kauft Jonas"):  # two others are for both: no word about it
        assert h.changed_by(lambda text=text: h.say(text)) == (unknown, []), text
    said, changed = h.changed_by(lambda: h.say("Jonas macht die Überraschung"))
    assert ("Kerzen" in said, changed) == (False, [])
    assert "Kuchen kaufen" in h.say("Kuchen ist fertig")  # she reads it, of course

    for text, wish, hint in (
        ("Geschenk für Jonas einpacken", "Geschenk packt Jonas ein", True),
        ("Gutschein kaufen", "Gutschein kauft Jonas", True),
        ("Geschenk für Mika kaufen", "Geschenk für Mika kauft Jonas", False),
    ):
        alarms(text)(h := home())
        asked = h.say(wish)
        assert ("Jonas liest dann diesen Text." in asked) == hint, asked
        said, changed = h.changed_by(lambda h=h: h.say("ok"))
        assert (changed == []) == hint, said
        assert not hint or ("dann schreib ja" in said and h.changed_by(lambda h=h: h.say("ja"))[1] != [])
    for text, change, hint in (  # he has made it himself, or she has said that it is private
        ("Gutschein kaufen", f"from_member = {JONAS}", False),
        ("Reifen wechseln", "private = 1", True),
        ("Reifen wechseln", "private = 0", False),
    ):
        alarms(text)(h := home())
        h.conn.execute(f"UPDATE reminder SET {change} WHERE id = 20")  # noqa: S608
        asked = h.say(f"{text.split()[0]} macht Jonas")
        assert "Soll ich Jonas" in asked and ("liest dann diesen Text." in asked) == hint, asked


def test_two_matters_are_kept_together_or_not_at_all(home: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    h = home()
    with monkeypatch.context() as patch:
        patch.setattr(keep, "set_stock", lambda *args: False)
        said, changed = h.changed_by(lambda: h.say("Kostüm ist besorgt und Futter ist bestellt"))
    assert (said, changed) == (chat_match.ENTRY_FAILED_TEXT, [])
    said, changed = h.changed_by(lambda: h.say("Kostüm ist besorgt und Futter ist bestellt"))
    assert changed == ["Kostüm: done", "stock: 1-02-02"]
    # the report to the other parent belongs to it too
    h.say("Turnhalle hab ich")
    with monkeypatch.context() as patch:
        patch.setattr(keep, "report", lambda *args: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            h.say("ja")
    assert h.changed_by(lambda: h.say("ja"))[1] == ["Turnhalle: done", "Turnhalle: told done"]


def test_a_damaged_mark_or_entry_does_not_stop_the_answers(home: Any) -> None:
    h = home()
    [(stock,)] = h.conn.execute("SELECT entry_id FROM stock").fetchall()
    for key, value in ((f"stock-{stock}", "9-gestern"), (f"did-{h.bin}", "2027-02-31")):
        h.conn.execute("INSERT INTO app_meta (key, value) VALUES (?, ?)", (key, value))
    assert keep.stock_states(h.conn, ANNA) == {} and keep.done_on(h.conn, ANNA) == {}
    assert h.changed_by(lambda: h.say("Futter ist bestellt"))[1] == ["stock: 1-02-02"]

    for table, text, wanted in (("fact", "Turnen fällt aus", []), ("plan", "erledigt", DONE)):
        h = home()
        h.conn.execute("PRAGMA foreign_keys = OFF")
        h.conn.execute("DROP TRIGGER IF EXISTS fact_frozen")
        h.conn.execute(f"DELETE FROM {table} WHERE entry_id = (SELECT max(entry_id) FROM {table})")  # noqa: S608
        said, changed = h.changed_by(lambda h=h, text=text: h.say(text))
        assert (UNKNOWN in said, changed) == (not wanted, wanted), text


# ---- 3.6: a sentence without a thing -------------------------------------------------------------------------------


def reminded(h: Home) -> None:
    """The reminder is the last text; nothing else has gone out."""


def after(kind: str) -> Callable[[Home], None]:
    return lambda h: h.last(kind, h.bin if kind == "rhythm" else None)


def alone(h: Home) -> None:
    """Only the bin waits."""
    h.conn.execute("INSERT INTO receipt (reminder_id, kind, at) VALUES (?, 'done', ?)", (SENT, int(h.now.timestamp())))
    h.last("rhythm", h.bin)


def nobody(h: Home) -> None:
    h.conn.execute("DELETE FROM reminder WHERE id = ?", (SENT,))
    h.say("Papiertonne ist draußen")


DONE = ["Schuhe: done"]
TOMORROW = ["Schuhe: later", "Schuhe: new Anna 02-03 17:00"]
BARE: dict[str, tuple[Callable[[Home], None], str, list[str], str, str, list[str]]] = {
    # situation, sentence, what it changes, answer | nearly the same, what that changes
    "reminder, done": (reminded, "hab ich schon", DONE, "Erledigt", "hab ich schon?", []),
    "reminder, ok": (reminded, "👍", DONE, "Erledigt", "danke", []),
    "reminder, tomorrow": (reminded, "mach ich morgen", TOMORROW, "am Mi 03.02. um 17:00", "mach ich gleich", []),
    "reminder, not today": (reminded, "heute nicht mehr", TOMORROW, "am Mi 03.02.", "heute", []),
    "reminder, the other": (
        reminded,
        "kann Jonas?",
        [],
        "Soll ich Jonas statt dir am Mi 03.02. um 17:00 Uhr an „Schuhe für Mika kaufen“ erinnern?",
        "kann Lena?",
        [],
    ),
    "the week, ok": (after("weekly"), "ok", [], "Gut.", "erledigt Schuhe", DONE),
    "rhythm, done": (alone, "erledigt", ["did: 02-03"], "Papiertonne", "ok", []),
    "rhythm and shoes, done": (after("rhythm"), "erledigt", [], "1 „Schuhe für Mika kaufen“ (Erinnerung)", "ok", []),
    "a change, done": (
        after("changed"),
        "erledigt",
        [],
        "2 „Papiertonne rausstellen“ (Mi 03.02.)",
        "ok",
        [],
    ),
    "a change, tomorrow": (
        after("changed"),
        "mach ich morgen",
        [],
        "auf Mi 03.02. um 17:00 Uhr verschieben?",
        "danke dir",
        [],
    ),
    "nothing waits": (nobody, "erledigt", [], "Es wartet gerade nichts", "ok", []),
    "a time was asked": (after("time"), "mach ich morgen", [], "", "danke", []),
}


@pytest.mark.parametrize("name", BARE)
def test_a_sentence_without_a_thing_means_the_last_text(home: Any, name: str) -> None:
    before, text, wanted, part, near, near_wanted = BARE[name]
    before(h := home())
    said, changed = h.changed_by(lambda: h.say(text))
    assert (changed, part in said) == (wanted, True), said
    before(other := home())
    assert other.changed_by(lambda: other.say(near))[1] == near_wanted


# ---- the rest ------------------------------------------------------------------------------------------------------


def test_ok_after_zurueck_ticks_nothing(home: Any) -> None:
    h = home()
    was = h.things()
    h.say("Kostüm ist besorgt")
    assert "ist wieder offen" in h.say("zurück")
    assert h.things() == was
    assert h.changed_by(lambda: h.say("ok")) == ("Gut.", [])
    assert h.changed_by(lambda: h.say("Kostüm ist besorgt"))[1] == ["Kostüm: done"]


def test_a_step_of_a_proposal_is_no_step_yet(home: Any) -> None:
    h = home()
    trip = Plan(
        "Zoo",
        "occasion",
        "Zoo",
        day(3, 1),
        None,
        True,
        "person",
        (Step("Tickets buchen", day(2, 20), False, "open"), Step("Proviant packen", day(2, 28), False, "open")),
    )
    number = seen(h.conn, add(h.conn, trip, now=int(h.now.timestamp())))
    said, changed = h.changed_by(lambda: h.say("Tickets sind gebucht"))
    assert (f"Schreib: ja {number}" in said, changed) == (True, [])
    memory.activate(h.conn, ANNA, number, int(h.now.timestamp()))
    assert h.changed_by(lambda: h.say("Tickets sind gebucht"))[1] == ["Tickets: done"]


def test_a_message_that_crossed_a_text_ticks_only_what_it_names(home: Any) -> None:
    """Written at 17:30, before the bin was announced at 19:00 and before moss asked something."""

    def early(now: int) -> Knew:
        return Knew(ts(day(2, 2), 17) + 1800, lambda at: at, lambda number: None)

    h = home()
    h.last("rhythm", h.bin)
    said, changed = h.changed_by(lambda: h.say("hab ich schon", knew=early))
    assert ("Das kam vor meiner letzten Nachricht.\nWas meinst du?" in said, changed) == (True, [])
    named = home()
    named.say("Erinnere mich morgen um 8 Uhr an Brot")
    said, changed = named.changed_by(lambda: named.say("Kostüm ist fertig", knew=early))
    assert (said.endswith("Meine Frage ist noch offen."), changed) == (True, ["Kostüm: done"])
    assert "Gespeichert" in named.say("ja")
    unclear = home()
    unclear.say("Erinnere mich morgen um 8 Uhr an Brot")
    said, changed = unclear.changed_by(lambda: unclear.say("Kuchen ist fertig", knew=early))
    assert ("Was meinst du?" in said, changed) == (False, [])  # one question at a time: the other one stays
    assert "Gespeichert" in unclear.say("ja")
    replied = home()
    replied.last("rhythm", replied.bin)
    replied.now += timedelta(seconds=5)
    [one] = chat.respond(
        replied.conn,
        ANNA,
        Inbound(WHO[ANNA], "mach ich morgen", quoted="Erinnerung: Schuhe für Mika kaufen"),
        replied.now,
        knew=early(0),
    )
    assert "„Schuhe für Mika kaufen“: Ich erinnere dich am Mi 03.02. um 17:00 Uhr." in one.text


def test_two_bins_on_one_day_are_two(home: Any) -> None:
    h = home()
    h.put(Rhythm("Biotonne rausstellen", day(1, 6), 1, "week", 1, time(19)))
    said, changed = h.changed_by(lambda: h.say("Müll ist draußen"))
    assert ("1 „Papiertonne rausstellen“ (Mi 03.02.)\n2 „Biotonne rausstellen“ (Mi 03.02.)" in said, changed) == (
        True,
        [],
    )
    assert len(h.changed_by(lambda: h.say("beide"))[1]) == 2


def test_nothing_private_of_the_other_can_be_heard(home: Any) -> None:
    """The same sentences in a home where the private things do not exist get the very same answers."""
    texts = (
        "Kette ist bestellt",
        "Jonas macht das Geschenk",
        "Konzertkarten hab ich",
        "ist die Kette bestellt?",
        "Auto ist beim TÜV gewesen",
        "Auto zum TÜV gebracht",
        "Kuchen ist fertig",
    )
    plain, secret = home(), home()
    steps = [Step(t, day(2, 10), False, "member", JONAS) for t in ("Kette bestellen", "Geschenk besorgen")]
    secret.plan(
        "Geburtstag Anna", day(4, 2), *steps, Step("Kuchen kaufen", day(2, 4), False, "open"), private=True, by=JONAS
    )
    plain.conn.execute("DELETE FROM reminder WHERE id = ?", (CAR,))
    heard = []
    for one in (plain, secret):
        receipt.begin(0)  # both are the same parents, and moss remembers its last answers by them
        heard.append([one.say(text) for text in texts])
    assert heard[0] == heard[1]
    # Jonas has them, and giving his own away is as if there were none: the answer would show it on her side
    assert secret.changed_by(lambda: secret.say("Kette ist bestellt", JONAS))[1] == ["Kette: done"]
    said, changed = secret.changed_by(lambda: secret.say("Anna macht das Geschenk", JONAS))
    assert (said, changed) == (plain.say("Anna macht das Geschenk", JONAS), [])


def test_the_other_reads_a_report_once_and_can_open_the_step_again(home: Any) -> None:
    h = home()
    number = h.step("Turnhalle anfragen")
    today, now = day(2, 3), ts(day(2, 3), 7)
    h.say("Jonas hat die Halle angefragt")
    part = chat_match.daily(h.conn, JONAS, today, now)
    assert part is not None and part.sent is not None
    [line] = part.lines
    assert line.text == (
        f"Anna hat gemeldet: {number} „Turnhalle anfragen“ ist erledigt. Stimmt nicht? Schreib: {number} ist noch offen"
    )
    assert chat_match.daily(h.conn, ANNA, today, now) is None
    part.sent((number,))
    assert chat_match.daily(h.conn, JONAS, day(2, 4), ts(day(2, 4), 7)) is None  # once
    said, changed = h.changed_by(lambda: h.say(f"{number} ist noch offen", JONAS))
    assert "Turnhalle: open" in changed, said
    assert [(one.step_id, one.what) for one in keep.reports(h.conn, ANNA)] == [(number, "reopened")]
    assert keep.reports(h.conn, JONAS) == ()  # he knows
    h.conn.execute("DELETE FROM step WHERE id = ?", (number,))
    assert chat_match.daily(h.conn, ANNA, today, now) is None  # a deleted step is not told, and not counted


def test_in_the_talk_about_a_plan_only_a_clear_tick_counts(home: Any) -> None:
    h = home()
    [(number,)] = h.conn.execute("SELECT entry_id FROM step WHERE text = 'Turnhalle anfragen'").fetchall()
    now = int(h.now.timestamp())
    chat_plans._state(ANNA).shown = chat_plans._Shown(number, (), now, now)
    assert chat_plans.in_talk(ANNA, now)
    said, changed = h.changed_by(lambda: h.say("Einladungen sind verteilt"))
    assert changed == ["Einladungen: done"]
    assert f"schreib: antwort {number}: Einladungen sind verteilt" in said
    assert "Was meinst du?" not in h.changed_by(lambda: h.say("Kuchen ist fertig"))[0]
    chat_plans._state(ANNA).shown = chat_plans._Shown(number, (), now, now)
    h.say(f"antwort {number}: Kostüm ist besorgt")  # a command stays one
    assert h.things()[("step", h.step("Kostüm für Mika besorgen"))][1].startswith("open")


def test_an_ordered_stock_is_asked_about_after_a_week(home: Any) -> None:
    h = home()

    def lines(on: date) -> str:
        items = agenda.daily(h.conn, ANNA, on, last_daily=on - timedelta(days=1))
        said = briefing.daily_text(h.conn, ANNA, items, on).split("\n")
        return "\n".join(line for line in said if "Katzenfutter" in line)

    assert "bestellen" in lines(day(2, 3))
    h.say("Katzenfutter ist bestellt")
    assert [lines(day(2, n)) != "" for n in (3, 8, 9, 10)] == [False, False, True, False]
    assert "ist bestellt, seit Di 02.02. Ist es da? Schreib: Katzenfutter ist da" in lines(day(2, 9))
    h.say("Katzenfutter ist da")
    assert lines(day(2, 9)) == ""
    # the reminder of the same name: ordered is not yet there
    for text, state in (("Katzenfutter bestellen", "1-02-02"), ("Katzenfutter kaufen", "2-02-02")):
        twin = home()
        put_row(twin.conn, 9, int(twin.now.timestamp()), text=text)
        assert sorted(twin.changed_by(lambda twin=twin: twin.say("erledigt"))[1]) == [
            "Katzenfutter: done",
            f"stock: {state}",
        ]  # type: ignore[misc]


def test_what_claude_has_understood_is_only_asked(home: Any) -> None:
    h = home()
    wish = Wish("erledigt", None, "dem Kostüm")
    now = int(h.now.timestamp())
    said, changed = h.changed_by(
        lambda: chat_match.handle(h.conn, ANNA, "das mit dem Kostüm hätten wir", now, None, wish) or ""
    )
    assert ("Kostüm für Mika besorgen“" in said and said.endswith("ja oder nein"), changed) == (True, [])
    assert (
        chat_match.handle(h.conn, ANNA, "das mit der Steuer", now, None, Wish("erledigt", None, "der Steuer")) is None
    )
    assert h.changed_by(lambda: h.say("ja"))[1] == ["Kostüm: done"]


def test_finished_by_hand_and_done_before_its_day(home: Any) -> None:
    here = home()
    for text in ("Kostüm ist genäht", "Einladungen sind fertig gebastelt", "Kostüm ist fast fertig genäht"):
        assert here.changed_by(lambda text=text: here.say(text))[1] == [], text
    here.say("nein")
    assert here.changed_by(lambda: here.say("Kostüm ist fertig genäht"))[1] == ["Kostüm: done"]

    bath = here.put(Rhythm("Bad putzen", day(1, 9), 1, "week", 0, None))
    for text in ("Küche geputzt", "Bad ist fertig", "Bad noch nicht geputzt"):
        assert "Bad putzen" not in here.say(text), text
    asked, news = here.changed_by(lambda: here.say("Bad geputzt"))
    assert asked == "„Bad putzen“ für Sa 06.02. erledigt? ja oder nein" and news == []
    here.say("ja")
    assert keep.done_on(here.conn, ANNA)[bath] == day(2, 6)


def test_a_reminder_goes_to_the_other_at_the_time_that_was_asked(home: Any) -> None:
    for text, when, new in (
        ("Schuhe kauft Jonas", "Mi 03.02. um 17:00", "Schuhe: new Jonas 02-03 17:00"),  # it has gone out: tomorrow
        ("Elternbeitrag überweist Jonas", "Do 04.02. um 09:00", "Elternbeitrag: new Jonas 02-04 09:00"),
        (
            "Elternbeitrag überweist Jonas am Freitag um 8 Uhr",
            "Fr 05.02. um 08:00",
            "Elternbeitrag: new Jonas 02-05 08:00",
        ),
    ):
        h = home()
        asked, news = h.changed_by(lambda h=h, text=text: h.say(text))
        assert f"Jonas statt dir am {when} Uhr an" in asked and news == []
        assert h.changed_by(lambda h=h: h.say("nein"))[1] == []
        h.say(text)
        said, news = h.changed_by(lambda h=h: h.say("ja"))
        assert f"{when} Uhr. Dich erinnere ich nicht mehr." in said
        assert news == sorted([new, f"{new.split(':')[0]}: done"])
        back = h.say("zurück")
        assert back.count("Zurückgenommen") == 1 and "ist wieder offen" in back
        assert "Die Erinnerung für Jonas entfällt, falls" in back


def test_what_is_done_is_not_asked_about_for_another_word(home: Any) -> None:
    h = home()
    h.conn.execute("DELETE FROM reminder WHERE id = ?", (GLOVES,))
    said, news = h.changed_by(lambda: h.say("Kostüm, Schuhe und Handschuhe sind gekauft"))
    assert news == ["Kostüm: done", "Schuhe: done"] and "Meinst du" not in said
    assert said.endswith("noch einmal allein: „Handschuhe sind gekauft“")
    h.say("zurück")
    said, news = h.changed_by(lambda: h.say("Kostüm und Handschuhe sind gekauft"))
    assert news == ["Kostüm: done"] and said.endswith("Meinst du „Schuhe für Mika kaufen“? ja oder nein")


def test_a_report_about_something_else_leaves_the_question_open(home: Any) -> None:
    ask = "Erinnere mich morgen um 9 Uhr an die Regenjacke"
    for question, text, is_open in (
        (ask, "Schuhe erledigt", True),
        (ask, "Regenjacke erledigt", False),
        (ask, "Kuchen ist fertig", False),  # moss has to ask itself
        ("Erinnere mich morgen um 9 Uhr an Schuhe für Mika", "Schuhe sind gekauft", False),
        ("Turnbeutel flicken", "Schuhe erledigt", False),  # nobody has asked for that offer
    ):
        h = home()
        h.say(question)
        said, news = h.changed_by(lambda h=h, text=text: h.say(text))
        assert said.endswith("zurück\nMeine Frage ist noch offen.") == is_open, said
        assert news == (["Schuhe: done"] if "Schuhe" in text else [])
        assert h.changed_by(lambda h=h: h.say("ja"))[1] == (["die: new Anna 02-03 09:00"] if is_open else [])
    h = home()
    number = h.step("Kostüm für Mika besorgen")
    for text, left in (("Schuhe erledigt", ["Kostüm: dropped"]), ("Kostüm ist besorgt", [])):
        h.say(f"streiche {number}")
        assert ("noch offen" in h.say(text)) == bool(left)
        assert h.changed_by(lambda h=h: h.say("ja"))[1] == left
        h.say("zurück")


def test_a_date_that_the_workshop_has_free_is_not_the_day_for_the_call(home: Callable[[], Home]) -> None:
    for text, is_a_date in (
        ("werkstatt hat erst am 7.4. um 8 was frei", True),
        ("die werkstatt hat erst am 7.4. einen termin", True),
        ("werkstatt erst am 7.4. um 8", False),  # this does move the call
    ):
        h = home()
        h.alarm(77, ANNA, "die werkstatt anrufen wegen der reifen", ts(day(2, 2), 18))
        said, changed = h.changed_by(lambda h=h, text=text: h.say(text))  # type: ignore[misc]
        assert ("Ist „die werkstatt anrufen wegen der reifen“ erledigt? ja oder nein" in said) is is_a_date, said
        if not is_a_date:
            assert "07.04." in said and "erinnere ich dich" not in said, said
            continue
        assert changed == [] and "verschieben" not in said
        way = said.split("wenn du schreibst: ")[1].splitlines()[0]
        assert way.endswith("an Werkstatt") and "Richtig?" in h.say(way), said
        h = home()
        h.alarm(77, ANNA, "die werkstatt anrufen wegen der reifen", ts(day(2, 2), 18))
        h.say(text)
        assert h.changed_by(lambda h=h: h.say("ja"))[1] == ["die: done"]  # type: ignore[misc]
