"""Part V8: every command in every reply about plans does what the reply says, typed exactly as it is printed.

One family with every kind of plan gets each message with each number, once from each parent. From each reply the
commands are taken out again, by their form alone. Each one is typed in the state right after the reply, and those of
one undo also one after the other. What nobody has said stands as "…" in a command, and with it nothing may change.
What stands beside a command in „…“ must be what the command is about, and no stored text stands outside „…“.
"""

import copy
import itertools
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, World, put_row
from llm_world import ScriptedClaude, make_engine
from memory_world import TODAY, active, add, dump, person, plan, set_status, step

from moss import chat, chat_plans, memory, receipt
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import UNSEEN_TEXT
from moss.memory import Plan, Step
from moss.store import link_person

WHO = "ich|beide|offen|der andere|Anna|Jonas|anna|jonas"
WORDS = "erledigt|streiche|verschiebe|zeig|ja|nein|notiz|antwort|folgetermin|plane|denk|dazu|vorbereiten|gemeinsam"
# a number or the gap has to follow, so "Antworte ja oder nein" and "ich, beide oder offen" are no commands
PRINTED = re.compile(
    rf"(?<![\w„])(?:(?P<text>(?:notiz|antwort|folgetermin|dazu|vorbereiten)(?: \d+:)? (?:…|(?<=: )[^\n]+)"
    r"|(?:(?<=: )|(?<=\n))plane [^\n]+)"
    rf"|(?P<move>verschiebe \d+ auf (?:…|[\d.]*\d\b\.?))|(?P<plain>(?:{WORDS}|{WHO})(?: \d+)+))"
)
FAR = date(2027, 3, 12)
MINE: dict[str, Any] = {"owner": "member", "member_id": M1}
YOURS: dict[str, Any] = {"owner": "member", "member_id": M2}
SECRET = {M1: "Schnurbelwutz", M2: "Papierkram"}  # stands only in private plans of the other parent
Kept = dict[tuple[str, str], tuple[Any, ...]]


def printed(reply: str) -> list[str]:
    return [m[0] for m in PRINTED.finditer(reply)]


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    chat_plans._states.clear()
    world = World(tmp_path)
    c = world.conn
    add(c, person("Leni"))  # an open question that is no plan
    for member, name in ((M1, "Anna Muster"), (M2, "Jonas")):
        number = add(c, person(name, nicknames=(), role="parent", born_on=None))
        assert link_person(c, member, number)
        assert memory.activate(c, member, number, NOW).outcome == "activated"
    active(c, plan("Geburtstag", target_on=FAR, note="Halle war kalt", steps=(
        step("Ort buchen", due_on=TODAY, owner="both"), step("Saft kaufen", due_on=TODAY, **YOURS),
        step("Kuchen backen", due_on=FAR), step("Kuchen holen", due_on=FAR, **MINE))))  # fmt: skip
    active(c, plan("Sommerfest", steps=(step("Zelt leihen", due_on=TODAY),)))
    for member, name in ((M1, SECRET[M2]), (M2, SECRET[M1])):
        active(c, plan(f"{name}fest", steps=(step(f"{name} holen", due_on=TODAY),)), by=member, private=True)
        steps = (step(f"{name} planen"), step(f"{name} suchen"))
        add(c, plan(f"{name}fahrt", steps=steps), by=member, private=True)
    add(c, plan("Fasching", origin="text", steps=(
        step("Kostüm nähen", due_fixed=True, **MINE), step("Krapfen bestellen"), step("Schminke kaufen", owner="both"),
        step("Musik suchen", **YOURS))))  # fmt: skip
    add(c, plan("Flohmarkt", steps=(step("Tisch anmelden"),), questions=("Welcher Platz?",)))
    child = active(c, person("Mika", born_on=date(2025, 4, 10)))
    for name, store in (("U7", active), ("U8", add)):
        texts = (chat_plans._APPOINTMENT.format(name), chat_plans._VISIT.format(name))
        steps = (Step(texts[0], TODAY, False, "open"), Step(texts[1], FAR, True, "open"))
        store(c, Plan(name, "checkup", name, TODAY, date(2027, 7, 9), True, "code", steps, about=child), health=True)
    done = add(c, plan("Herbstfest", steps=(step("Laub sammeln"),)))
    c.execute("UPDATE step SET status = 'done' WHERE entry_id = ?", (done,))
    set_status(c, done, "done")
    set_status(c, add(c, plan("Kinotag", steps=(step("Karten holen"),))), "rejected")
    for member in (M1, M2):  # moss itself makes these private
        text = f"plane Geschenk für {'Jonas' if member == M1 else 'Anna'} am 2.5."
        chat.respond(c, member, Inbound(CLI_LOCAL, text), NOW_DT)
    c.execute("DELETE FROM app_meta WHERE key LIKE 'shown-%'")
    for number, member in ((1, M1), (2, M2)):
        put_row(c, number, NOW - 60, member=member)
    chat_plans._states.clear()
    yield world
    world.close()
    chat_plans._states.clear()


class Family:
    """One parent in front of the store, and a way back to a moment before."""

    def __init__(self, w: World, me: int) -> None:
        self.conn, self.me, self.other = w.conn, me, M1 + M2 - me
        self.owners = {
            **dict.fromkeys(("ich", "Anna" if me == M1 else "Jonas", "anna" if me == M1 else "jonas"), ("member", me)),
            **dict.fromkeys(
                ("der andere", "Jonas" if me == M1 else "Anna", "jonas" if me == M1 else "anna"),
                ("member", self.other),
            ),
            "beide": ("both", None),
            "offen": ("open", None),
        }

    def saved(self) -> tuple[sqlite3.Connection, Any, Any, Any]:
        store = sqlite3.connect(":memory:")
        self.conn.backup(store)
        return store, copy.deepcopy(chat_plans._states), dict(chat_plans._newer), dict(receipt._texts)

    def back(self, to: tuple[sqlite3.Connection, Any, Any, Any]) -> None:
        to[0].backup(self.conn)
        chat_plans._states.clear()
        chat_plans._states.update(copy.deepcopy(to[1]))
        chat_plans._newer.clear()
        chat_plans._newer.update(to[2])
        receipt._texts.clear()  # else a text from a branch that is given up counts as the last one
        receipt._texts.update(to[3])

    def say(self, text: str, *script: Any, delay: int = 0) -> str:
        engine = make_engine(ScriptedClaude(*script), wall_start=NOW_DT).engine if script else None
        now = NOW_DT + timedelta(seconds=delay)
        [out] = chat.respond(self.conn, self.me, Inbound(CLI_LOCAL, text), now, engine=engine)
        return out.text

    def plans(self) -> dict[int, tuple[memory.Entry, Plan]]:
        found = [e for s in ("active", "proposed", "done") for e in memory.entries(self.conn, self.me, "plan", s)]
        return {e.id: (e, e.content) for e in found if isinstance(e.content, Plan)}

    def kept(self) -> Kept:
        """Everything about the steps but their numbers, which a proposal changes."""
        return {
            (p.title, s.text): (s.status, s.owner, s.member_id, s.due_on)
            for _, p in self.plans().values()
            for s in p.steps
        }

    def steps(self) -> dict[int, tuple[str, str]]:
        return {s.id: (p.title, s.text) for _, p in self.plans().values() for s in p.steps if s.id is not None}


def in_full(f: Family, number: int) -> str:
    """The proposal as the chat shows it."""
    entry = memory.entry(f.conn, f.me, number)
    assert entry is not None and isinstance(entry.content, Plan)
    read = "" if entry.private else f" {chat_plans.BOTH_READ_ANSWERS}"
    how = f"{chat_plans.ANSWER_FREELY}{read}" if entry.content.questions else ""
    text = chat_plans.plan_text(f.conn, f.me, number, NOW, how)
    assert text is not None and how in text
    return text


def parts(command: str) -> tuple[str, list[int], str]:
    m = re.fullmatch(rf"({WORDS}|{WHO})((?: \d+)*)(?::? ?(?:auf )?(.*))?", command)
    assert m is not None, command
    return m[1], [int(n) for n in m[2].split()], m[3]


def about(f: Family, command: str) -> list[str]:
    """What the numbers of this command are, by its word: plans or steps. A new plan has only its title."""
    if command.startswith("plane "):
        return [re.sub(r"^plane (?:privat )?|(?: am [\d.]+)?(?:: .*)?$", "", command)]
    word, named, _ = parts(command)
    if word in ("ja", "nein", "zeig", "notiz", "dazu", "folgetermin", "gemeinsam", "antwort", "denk", "vorbereiten"):
        found = [memory.entry(f.conn, f.me, n) for n in named]
        return [memory.label(e.content) for e in found if e is not None]
    return [f.steps()[n][1] for n in named]


FILL = {
    "verschiebe": "12.2.",
    "folgetermin": "12.2.",
    "notiz": "Mehr Eis",
    "antwort": "Mehr Eis",
    "vorbereiten": "Einladung",
}


def filled(command: str) -> str:
    """The gap with a real value: a day behind "am", "bis" and "auf", else what the word asks for."""
    word = command.split()[0]
    if word in ("plane", "dazu") and not re.search(r"(?:am|bis) …", command):
        return command.replace("…", "Mehr Eis am 12.2.")
    return command.replace("…", FILL.get(word, "12.2."))


def check_new(f: Family, command: str, plans: dict[int, tuple[memory.Entry, Plan]], before: Kept, why: Any) -> None:
    """A command that makes something new: it is there, in the right plan, and all else is as before."""
    word, number = command.split()[0], re.search(r"\d+", command)
    now, had = f.plans(), {s.id for _, p in plans.values() for s in p.steps}
    fresh = {n: at for n, at in now.items() if n not in plans}
    assert len(fresh) == 1, why
    [(entry, content)] = fresh.values()
    assert entry.created_by == f.me or word == "dazu", why
    after = f.kept()
    if word == "plane":
        head = re.sub(r"^plane (?:privat )?|(?: am [\d.]+)?(?:: .*)?$", "", command)
        assert content.title == head and entry.private is (" privat " in command or "Geschenk" in head), why
        assert {k: after[k] for k in before} == before, why
        return
    assert number is not None
    old, was = plans[int(number[0])]
    if word == "gemeinsam":
        assert old.private and not entry.private and int(number[0]) not in now, why
        assert replace(content, steps=()) == replace(was, steps=()) and after == before, why
    elif word == "folgetermin":
        assert content.title == f"Folgetermin: {was.title}" and entry.health and entry.private is old.private, why
        assert {k: after[k] for k in before} == before, why
    else:
        text = re.sub(r"^dazu \d+: | (?:am|bis) [\d.]+$", "", command)
        assert [s.text for s in content.steps if s.id not in had][-1] == text, why
        gift = "Geschenk" in text and not old.private
        assert content.title == (text if gift else f"Ergänzung: {was.title}" if old.status == "active" else was.title)
        assert entry.private is (old.private or gift) and entry.health >= old.health, why
        assert {k: after[k] for k in before} == before, why


def check(f: Family, command: str) -> None:
    """Type it. It must do what its words say to the things it names, and nothing else."""
    before, at, plans, whole = f.kept(), f.steps(), f.plans(), dump(f.conn)
    number = re.search(r"\d+", command)
    was = None if number is None else memory.entry(f.conn, f.me, int(number[0]))
    if command.startswith("ja ") and was is not None and isinstance(was.content, Plan):
        if was.id not in memory.marks(f.conn, f.me, "shown"):  # it is shown first, and the same command counts then
            reply = f.say(command, delay=1)
            assert reply == f"{UNSEEN_TEXT}\n\n{in_full(f, was.id)}", (command, reply)
            assert f.kept() == before and command in printed(reply), (command, reply)
    reply = f.say(command, delay=2)
    after, why = f.kept(), (command, reply)
    if "…" in command:
        assert dump(f.conn) == whole, why
        if number is not None:  # with the gap filled, the thing with this number changes
            check(f, filled(command))
        return
    if command == "plane das":  # no text stands before it here
        assert dump(f.conn) == whole and reply.startswith("Welchen Text meinst du?"), why
        return
    if command.split()[0] in ("plane", "dazu", "folgetermin", "gemeinsam"):
        check_new(f, command, plans, before, why)
        return
    word, named, rest = parts(command)
    if word in ("antwort", "denk", "vorbereiten"):  # only noted, or there is no access to Claude here
        [n] = named
        title = plans[n][1].title
        said = f"Notiert für „{title}“: „{rest}“." if word == "antwort" else chat_plans.CANNOT_THINK
        noted = [line for line in dump(f.conn) if line not in whole]
        assert reply.startswith(said) and len(noted) == (word == "antwort"), why
        assert all(line.startswith(f'INSERT INTO "plan_note" VALUES(1,{n},{f.me},NULL,') for line in noted), why
        assert [line for line in dump(f.conn) if line not in noted] == whole, why
        return
    if word in ("ja", "nein", "zeig", "notiz"):
        [n] = named
        found = memory.entry(f.conn, f.me, n)
        if word in ("ja", "nein"):
            assert was is not None and was.status == "proposed", why
            left = "deleted" if found is None else found.status
            assert left in (("active",) if word == "ja" else ("rejected", "deleted")), why
            return
        assert found is not None and isinstance(found.content, Plan), why
        if word == "notiz":
            old = plans[n][1].note
            assert found.content.note == (rest if old is None else f"{old}; {rest}") and after == before, why
            assert reply.startswith(f"Notiert zu „{found.content.title}“: "), why
            assert reply.endswith(" Das lest ihr beide.") is not found.private, why
        else:
            assert f" ({n})\n" in f"{reply}\n".partition("\n\n")[0] + "\n" and after == before, why
        return
    changed = {at[n] for n in named}  # a KeyError: a step that is not there
    for one, (status, owner, member, due) in before.items():
        if one in changed:
            if word == "erledigt":
                status = "done"
            elif word == "streiche":
                if one not in after:
                    continue  # gone from a proposal
                assert reply.endswith("streichen?"), why
            elif word == "verschiebe":
                day, month = map(int, rest.rstrip(".").split(".")[:2])
                due = date(2027, month, day)
            else:
                assert word in f.owners, f"{command} does not work yet"
                owner, member = f.owners[word]
        assert after[one] == (status, owner, member, due), why


def check_undo(f: Family, reply: str, before: Kept) -> None:
    """All of it in the printed order brings back what was there before."""
    undo = reply.partition("Zurücknehmen")[2].partition("\n\n")[0]  # below it stands how to answer the new proposal
    if not undo:
        return
    for command in printed(undo):
        check(f, command)
    for who, texts in re.findall(r"Danach noch: (.+?) und die neuen? Nummern? von (.+)\.", undo):
        by_text = {text: n for n, (_, text) in f.steps().items()}
        check(f, f"{who} {' '.join(str(by_text[text]) for text in re.findall('„(.+?)“', texts))}")
    assert f.kept() == before, reply


def stored_texts(f: Family) -> set[str]:
    found: set[str] = set()
    for table, column in (("plan", "title"), ("plan", "note"), ("step", "text"), ("fact", "name")):
        found |= {t for (t,) in f.conn.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL")}  # noqa: S608
    return found | {"Jonas", "Anna"}


def check_text(f: Family, text: str, reply: str) -> None:
    """What stands around the commands."""
    assert SECRET[f.me] not in reply
    assert "Beispiel" not in reply, reply  # an example would be something nobody has said
    bare = PRINTED.sub("", re.sub("„[^„“]*“", "", reply))
    titles = [(n, title) for n, title in f.conn.execute("SELECT entry_id, title FROM plan")]
    for number, stored in (*((n, text) for n, (_, text) in f.steps().items()), *titles):
        # with its number behind it a step or a plan of the list stands plain, the plan of a check-up with its child
        bare = re.sub(rf"^• {re.escape(stored)}(?: für \w+)?(?=(?:, .*)? \({number}\)$)", "", bare, flags=re.M)
    bare = re.sub(
        r", für (?:Jonas|Anna)(?= \(\d+\)$)|^Gut, (?:Jonas|Anna)(?= übernimmt)|(?<= übernimmt )(?:Jonas|Anna)(?=\.)",
        "",
        bare,
        flags=re.M,
    )
    bare = re.sub(r"(?:geht an \w+\. )?\w+ liest es im nächsten Briefing\.", "", bare)  # a parent, by name
    bare = re.sub(r"du oder \w+\?|(?<=Wann ist der Termin für die )U\d", "", bare)
    assert [t for t in stored_texts(f) if t in bare] == [], reply
    said = re.search(r"\d+\.\d+\.|Freitag", text)
    assert said is not None or re.search(r"verschiebe \d+ auf \d", reply) is None, reply  # moss makes up no day
    m = re.search(r"Meinst du ((?:„[^“]*“(?:, )?)+).*? Dann schreib[^:]*: (.+)", reply)
    beside = [(m[2], m[1])] if m is not None else []
    beside += re.findall(r"^(?:• )?(\S+ [\d ]+(?:auf \S+)?): („.*“)$", reply, re.M)
    beside += [
        (command, title) for title, command in re.findall(r"zu („[^“]*“): ((?:notiz|folgetermin) \d+: …)", reply)
    ]
    beside += [
        (command, title) for title, command in re.findall(r"zu („[^“]*“)[ ?:].*((?:dazu|folgetermin) \d+: .*…)", reply)
    ]
    # a question for a day or a note names the step or the plan somewhere before the command
    beside += [(command, step) for step, command in re.findall(r"^(„[^“]*“) \(„.*(verschiebe \d+ auf …)", reply, re.M)]
    beside += [
        (command, f"„zur {name} gehen“")
        for name, command in re.findall(
            r"Termin für die (\w+)(?: machen“.* Wann ist er)?\? .*(verschiebe \d+ auf …)", reply
        )
    ]
    beside += [(command, title) for title, command in re.findall(r"zu („[^“]*“) .*(notiz \d+: …)", reply)]
    for command, texts in beside:
        for one in printed(command):
            assert about(f, one) == re.findall("„(.+?)“", texts), reply
    beside += [
        (command, title)
        for title, command in re.findall(r"(„[^“]*“) hat mit Gesundheit zu tun.*(dazu \d+: …)", reply)
        + re.findall(r"zu („[^“]*“)(?: schreiben)?\?.* ((?:antwort|vorbereiten) \d+: …)", reply)
    ]
    beside += [  # below the proposal itself
        (command, title)
        for title, command in re.findall(r"Vorschlag [\w ]+: („[^“]*“)[^„]*?(?:\n.*)*?(antwort \d+: …)", reply)
    ]
    with_gap = {command for command in printed(reply) if re.search(r"^(?!plane).*\d.*…", command)}
    assert with_gap <= {one for command, _ in beside for one in printed(command)}, reply  # none without its name
    m = re.search(r"[Ss]chreib (ich[\w, ]*? oder offen) (?:und dahinter|vor)", reply)
    if m is not None:  # every word moss lets the parent choose from works for every step it can mean
        behind = re.search(r"dahinter (\d+)\.", reply)
        numbers = (
            [behind[1]] if behind is not None else re.findall(r"^(\d+): „", reply, re.M) or re.findall(r"\d+", text)
        )
        assert numbers, reply
        here = f.saved()
        for who in re.split(", | oder ", m[1]):
            for number in numbers:
                check(f, f"{who} {number}")
                f.back(here)


def settled(f: Family) -> int:
    return int(f.conn.execute("SELECT count(*) FROM receipt").fetchone()[0])


def check_ok(f: Family, here: Any, reply: str) -> None:
    """A reminder waits. `ok` right after a question or a command is not for it, and `erledigt` below another text of
    moss asks for it first."""
    asks = printed(reply) or "?" in re.sub("„[^“]*“", "", reply)
    for word in ("ok", "ja"):
        f.back(here)
        f.say(word, delay=1)
        assert not (asks or word == "ja") or settled(f) == 0, (reply, word)
    f.back(here)
    said = f.say("erledigt", delay=1)
    assert settled(f) == 0, reply
    if "?" not in re.sub("„[^“]*“", "", reply):
        assert said.startswith("Ist „") and said.endswith("erledigt?"), (reply, said)
        f.say("ja", delay=2)
        assert settled(f) == 1, reply


def check_reply(f: Family, start: Any, text: str, *script: Any) -> int:
    """How many commands the reply to this message names. Each of them was typed."""
    f.back(start)
    before = f.kept()
    reply = f.say(text, *script)
    check_text(f, text, reply)
    here, commands = f.saved(), printed(reply)
    check_ok(f, here, reply)
    for command in commands:
        f.back(here)
        check(f, command)
    f.back(here)
    check_undo(f, reply, before)
    return len(commands)


ONE = ("erledigt {}", "streiche {}", "verschiebe {}", "verschiebe {} auf 12.2.", "verschiebe {} auf gestern",
       "ich {}", "der andere {}", "Jonas {}", "zeig {}", "notiz {}: Mehr Eis", "{} erledigt", "{} auf 12.2.",
       "dazu {}: Saft kaufen bis 12.2.", "dazu {}: Geschenk für Jonas bis 12.2.", "folgetermin {}: 12.2.",
       "folgetermin {}: gestern", "gemeinsam {}", "notiz {}: Geschenk für Jonas", "antwort {}: Kuchen", "denk {}",
       "vorbereiten {}: Einladung", "vorbereiten {}", "zeig{}", "notiz {} Mehr Eis", "dazu {} Saft kaufen",
       "fertig {}", "ok {}", "Oma {}", "ja {}")  # fmt: skip
TWO = ("erledigt {} {}", "ich {} {}", "der andere {} {}", "streiche {} {}", "verschiebe {} und {} auf morgen",
       "ja {} {}", "zeig {} {}")  # fmt: skip
BOTH = pytest.mark.parametrize("me", [M1, M2])


@pytest.mark.parametrize(("form", "me"), list(zip(ONE, itertools.cycle((M1, M2)))))
def test_with_one_number(w: World, form: str, me: int) -> None:
    f = Family(w, me)
    start, highest = f.saved(), max(*f.steps(), *f.plans())
    named = sum(check_reply(f, start, form.format(n)) for n in [*range(1, highest + 1), 99])
    assert named > 0 or form in ("Oma {}", "nein {}")


def pairs(f: Family, of_plans: bool) -> list[tuple[int, int]]:
    """The pairs that differ in kind: every state of a plan with every state, every owner with every owner, and every
    single kind (state and owner together), each within one plan and across two."""
    kind: dict[int, tuple[int, Any, Any]] = {}
    for number, (entry, content) in f.plans().items():
        state = (entry.status, entry.private, entry.health)
        if of_plans:
            kind[number] = (number, state, len(content.steps) > 1)
        else:
            kind |= {s.id: (number, state, (s.owner, s.member_id, s.due_fixed)) for s in content.steps if s.id}
    seen: set[Any] = set()
    out = []
    for a, b in combinations(sorted(kind), 2):
        (plan_a, state_a, who_a), (plan_b, state_b, who_b) = kind[a], kind[b]
        same = plan_a == plan_b
        new = {(same, "states", state_a, state_b), (same, "owners", who_a, who_b)}
        new |= {(same, "first", state_a, who_a), (same, "second", state_b, who_b)}
        if not new <= seen:
            seen |= new
            out.append((a, b))
    return out


@pytest.mark.parametrize(("form", "me"), list(zip(TWO, itertools.cycle((M1, M2)))))
def test_with_two_numbers(w: World, form: str, me: int) -> None:
    f = Family(w, me)
    start = f.saved()
    named = sum(check_reply(f, start, form.format(a, b)) for a, b in pairs(f, form.startswith(("ja", "zeig"))))
    assert named > 0 or form.startswith("verschiebe")


@pytest.mark.parametrize(("who", "me"), [("ich", M1), ("beide", M2), ("offen", M1), ("der andere", M2)])
def test_a_whole_proposal_and_a_running_plan_at_once(w: World, who: str, me: int) -> None:
    f = Family(w, me)
    start = f.saved()
    runs, waits = ([n for n, at in f.steps().items() if at[0] == title] for title in ("Geburtstag", "Fasching"))
    for numbers in (waits, [*runs, *waits], [waits[3], *runs, waits[0]]):
        assert check_reply(f, start, f"{who} {' '.join(map(str, numbers))}") > 0


@pytest.mark.parametrize(("text", "me"), [
        *itertools.product(("streiche Schnurbelwutz", "streiche Papierkram"), (M1, M2)),
        *zip(("zeig", "notiz", "notiz Mehr Eis", "verschiebe", "streiche den Kuchen", "erledigt: Krapfen",
              "verschiebe die Krapfen auf 12.2.", "verschiebe die Krapfen auf bald", "plane",
              "plane Zoo", "plane Geschenk für Jonas am 12.2.",
              "plane Zoo am 12.2.: Karten bis 1.2., Brot", "plan Zoo am 12.2.", "dazu", "folgetermin 12.2.",
              "plane das", "antwort", "denk", "vorbereiten", "fertig", "zurück"), itertools.cycle((M1, M2))),
    ])  # fmt: skip
def test_without_a_number(w: World, text: str, me: int) -> None:
    f = Family(w, me)
    if SECRET[me] in text:
        assert f.say(text) == f.say("streiche Unbekanntes") == chat_plans.NO_MATCH_TEXT
    else:
        check_reply(f, f.saved(), text)


@pytest.mark.parametrize(
    ("intent", "when", "me"),
    [
        ("erledigt", None, M1),
        ("streichen", "auf 12.2.", M1),
        ("verschieben", "auf 12.2.", M2),
        ("verschieben", "bald", M2),
        ("übergeben", None, M1),
    ],
)
def test_what_claude_understood(w: World, intent: str, when: str | None, me: int) -> None:
    f = Family(w, me)
    start = f.saved()
    for thing in ("den Kuchen", "die Krapfen", "den Tisch", "das Zelt", SECRET[f.other]):
        for who in ("macht Jonas", "machen wir beide", "mache ich", "ist so eine Sache"):
            check_reply(f, start, f"{thing} {who} {when or ''}".strip(), Reading(intent, when, None))


@BOTH
def test_after_the_yes_to_a_step(w: World, me: int) -> None:
    f = Family(w, me)
    start, asked = f.saved(), 0
    for number, answer in ((n, word) for n in f.steps() for word in ("erledigt", "streiche")):
        f.back(start)
        if f.say(f"{answer} {number}").endswith("?"):
            asked += 1
            check_reply(f, f.saved(), "ja")
    assert asked > 0


@BOTH
def test_a_bare_note_goes_where_the_question_was(w: World, me: int) -> None:
    f = Family(w, me)
    start, asked = f.saved(), 0
    for number, (title, _) in f.steps().items():
        f.back(start)
        if not f.say(f"erledigt {number}").partition("Sonst: ")[2].startswith("notiz "):
            continue
        asked += 1
        here = f.saved()
        assert f.say("notiz Mehr Eis", delay=1).startswith(f"Notiert zu „{title}“: „Mehr Eis“.")
        f.back(here)
        reply = f.say("notiz Mehr Eis", delay=3601)
        check_text(f, "", reply)
        assert printed(reply) == [reply.partition("schreib: ")[2]]
        check(f, printed(reply)[0])
    assert asked == 2


@pytest.mark.parametrize(("bare", "me"), [("ja", M1), ("nein", M2), ("ok", M1), ("passt", M2)])
def test_a_yes_or_no_without_a_number(w: World, bare: str, me: int) -> None:
    f = Family(w, me)
    start, waiting = f.saved(), [n for n, (e, _) in f.plans().items() if e.status == "proposed"]
    assert len(waiting) > 3
    for some in (waiting[:1], waiting[1:3], waiting):
        f.back(start)
        for n in some:
            f.say(f"zeig {n}")
        assert check_reply(f, f.saved(), bare) == min(len(some), chat_plans.MAX_HITS)


@BOTH
def test_the_question_after_the_yes(w: World, me: int) -> None:
    f = Family(w, me)
    start, asked = f.saved(), 0
    for number, (entry, content) in f.plans().items():
        if entry.status != "proposed":
            continue
        f.back(start)
        f.say(f"zeig {number}")
        reply = f.say(f"ja {number}")
        check_text(f, "", reply)
        first = min((s for s in content.steps if s.status == "open"), key=lambda s: s.due_on, default=None)
        is_soon = first is not None and first.due_on <= TODAY + chat_plans.WHO_AHEAD
        named = re.search(r"Wer kümmert sich um „(.+)“, du oder (.+)\? Sonst erinnere ich", reply)
        assert (named is None) is (entry.private or first is None or first.owner != "open" or not is_soon), reply
        if named is None or first is None:
            continue
        assert named[1] == first.text, reply  # only the one that comes next
        here, asked = f.saved(), asked + 1
        for who in ("ich", "beide", named[2]):
            f.back(here)
            assert first.text in f.say(who)
    assert asked > 0


@BOTH
def test_the_old_number_of_a_changed_proposal(w: World, me: int) -> None:
    f = Family(w, me)
    start, renumbered = f.saved(), 0
    for number, (entry, content) in f.plans().items():
        if entry.status != "proposed":
            continue
        f.back(start)
        f.say(f"verschiebe {content.steps[0].id} auf 12.2.")
        here = f.saved()
        for word in ("ja", "nein", "zeig", "notiz"):
            commands = check_reply(f, here, f"{word} {number}")
            assert commands == 1 or word == "notiz"
        f.back(here)
        f.me, f.other = f.other, f.me
        assert (check_reply(f, here, f"ja {number}") == 1) is not entry.private
        f.me, f.other = f.other, f.me
        renumbered += 1
    assert renumbered > 3


def test_earlier_owners_in_a_proposal(w: World) -> None:
    f = Family(w, M1)
    _, b, c, d = (n for n, at in f.steps().items() if at[0] == "Fasching")
    *_, undo, how = f.say(f"ich {b} {c} {d}").split("\n\n")
    assert how.startswith("Einplanen: ja ") and undo.split("\n") == [
        f"Zurücknehmen: offen {max(f.steps()) - 2}",
        "Danach noch: beide und die neue Nummer von „Schminke kaufen“.",
        "Danach noch: der andere und die neue Nummer von „Musik suchen“.",
    ]


@pytest.mark.parametrize(
    ("reply", "found"),
    [
        ("Zurücknehmen, einzeln schreiben:\nbeide 3\nder andere 4 5", ["beide 3", "der andere 4 5"]),
        ("Schreib: verschiebe 3 auf 15.01. oder verschiebe 3 auf 22.01.2028", ["verschiebe 3 auf 15.01.",
         "verschiebe 3 auf 22.01.2028"]),
        ("Einplanen: ja 1. Weglassen: nein 1. Antworten: antwort 1: …", ["ja 1", "nein 1",
         "antwort 1: …"]),
        ("streiche 3: „ich 4“\nJa oder nein? Schreib ich, beide oder offen", ["streiche 3"]),
    ],
)  # fmt: skip
def test_null_control_the_commands_are_found(reply: str, found: list[str]) -> None:
    assert printed(reply) == found
