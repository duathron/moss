"""What would leave the house: the invented situations of `evals/thinking_cases.json` through the real filter.

    uv run --locked python -I scripts/thinking_cases.py [W1 P4 ...]
    uv run --locked python -I scripts/thinking_cases.py --stored [W1 P4 ...]
    uv run --locked python -I scripts/thinking_cases.py --real PATH_OF_THE_KEY_FILE [W1 P4 ...]

The first two send nothing and cost nothing. `--stored` runs the situations through `moss.thinking`, each with a store
of its own, takes the answers of Claude from `evals/thinking_answers.jsonl` and shows the plans that come of them. An
answer counts only for exactly the request it was given to; the others are reported as out of date.

`--real` asks Claude for the answers that are missing there, and only the owner starts it. Before each call it stops
if this one could lift the sum of all calls in the file over `CAP`. The same command goes on where it stopped.
Each situation has a fixed day, and one start opens the door for one day only: at the first missing answer of another
day it stops, and the next start goes on there. The limit of requests holds in each start, not per real day; over all
starts `CAP` holds, as long as the file with the answers is kept.

Without an option, for each situation it shows the texts as they would leave, the ages, the birthday
field, and what stays here: the texts the filter holds back and the words it hides because it does not know them.

What counts as known, which calendar entries belong together and which are planned already: `moss.thinking` decides.
Only the order of the texts is put together here, and no flag for private or health is set, because the invented
situations have neither. With an option `moss.thinking` builds the texts itself, from the memory.
"""

import fcntl
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal

from moss import memory, scheduler, thinking
from moss.auth import add_member
from moss.claude import RUN_SETTINGS, Answer, Door, Failed, ask, measuring_door, request_bytes
from moss.memory import Fact, Plan, Step
from moss.privacy import Filtered, Name, NotSent, Piece, outgoing
from moss.store import open_store

ROOT: Final = Path(__file__).parent.parent
CASES: Final = ROOT / "evals" / "thinking_cases.json"
STANDS: Final[dict[str, tuple[str, thinking.Standing]]] = {
    "geplant": (thinking.PLANNED, "planned"),
    "vorgeschlagen": (thinking.PROPOSED, "proposed"),
    "erledigt": (thinking.DONE, "done"),
    "abgelehnt": (thinking.REJECTED, "rejected"),
}
ORIGINS: Final[dict[str, Literal["person", "text", "outlook"]]] = {
    "auftrag": "person",
    "kita": "text",
    "kalender": "outlook",
}

ANSWERS: Final = ROOT / "evals" / "thinking_answers.jsonl"
CAP: Final = 3.0  # USD, for all calls in the file together
# USD per million tokens of Claude Sonnet 5.6 with 10 % on top for `inference_geo: us`, as in `scripts/claude_call.py`
PRICE_IN: Final = 2.0 * 1.1
PRICE_OUT: Final = 10.0 * 1.1
REQUESTS: Final = 2  # a call and its one retry
# reasons after which the request may have been billed; after any other the door did not send it
MAYBE_BILLED: Final = ("net", "http", "timeout", "size", "answer", "schema", "refusal", "length", "internal")

Case = dict[str, Any]


def load() -> tuple[tuple[Name, ...], list[Case]]:
    data = json.loads(CASES.read_text(encoding="utf-8"))
    names = tuple(
        Name(
            n["art"],
            n["name"],
            tuple(n["spitznamen"]),
            n["rolle"],
            None if n["geboren"] is None else date.fromisoformat(n["geboren"]),
        )
        for n in data["namen"]
    )
    return names, data["lagen"]


def day(text: str | None) -> date | None:
    return None if text is None else date.fromisoformat(text)


def events_of(case: Case) -> list[thinking.Event]:
    entries = [
        thinking.CalendarEntry(date.fromisoformat(e["tag"]), day(e["bis"]), e["titel"])
        for e in case.get("kalender", ())
    ]
    return thinking.merged(entries, date.fromisoformat(case["heute"]))


def subject_of(case: Case) -> thinking.Subject:
    text = case.get("text", "")
    return thinking.Subject(
        origin=ORIGINS[case["herkunft"]],
        day=day(case["zieltag"]),
        occasion=case.get("titel"),
        order=text if case["herkunft"] == "auftrag" else "",
        letter=text if case["herkunft"] == "kita" else "",
        note=case.get("notiz") or "",
    )


def subject_texts(case: Case) -> list[str]:
    subject = subject_of(case)
    label = {"person": thinking.ORDER, "text": thinking.LETTER}.get(subject.origin, "")
    if subject.occasion is not None and subject.day is not None:
        texts = [thinking.titled(thinking.SUBJECT, subject.occasion, subject.day)]
    elif case["geburtstag"] or subject.day is None:
        texts = [f"{thinking.SUBJECT}: {label}"]
    else:
        texts = [thinking.titled(thinking.SUBJECT, label, subject.day)]
    texts += [label + ":", case["text"]] if label else []
    texts += [thinking.LAST_YEAR + ":", subject.note] if subject.note else []
    return [*texts, thinking.known_sentence(subject)]


def texts_of(case: Case, names: tuple[Name, ...]) -> list[str]:
    think = case["lauf"] == "durchdenken"
    texts = subject_texts(case) if think else []
    roles = {"kind": "Kind", "elternteil": "Elternteil", "verwandte": "verwandt", "": "Tier"}
    texts += [f"{n.name}: {roles[n.rolle]}" for n in names if n.art in ("person", "tier")]
    if feet := case.get("fuesse"):
        measured = date.fromisoformat(feet["gemessen"])
        sizes = (feet["groesse"], feet["laenge_mm"], feet["breite_mm"])
        texts.append(thinking.shoes_text(feet["wer"], *sizes, measured))
    texts += [text for line in case.get("umstaende", ()) for text in (thinking.CIRCUMSTANCE + ":", line)]
    known: dict[int, thinking.Known] = {}
    for number, plan in enumerate(case.get("vorhaben", ()), 1):
        target, last = date.fromisoformat(plan["tag"]), day(plan.get("bis"))
        label, standing = STANDS[plan["stand"]]
        known[number] = thinking.Known(plan["titel"], plan["anlass"], target, last, standing)
        texts.append(thinking.titled(label, plan["titel"], target, last))
        for step in plan["schritte"]:
            texts.append(f"{thinking.STEP}: {step['text']}, {'erledigt' if step['erledigt'] else 'offen'}")
        texts += [thinking.LAST_YEAR + ":", plan["notiz"]] if plan["notiz"] else []
    label = thinking.OTHER_EVENT if think else thinking.EVENT
    for event in events_of(case):
        if not thinking.is_stored_birthday(event, names) and not thinking.is_repeat(event, known):
            texts.append(thinking.event_text(label, event))
    return texts


def pieces_of(case: Case, names: tuple[Name, ...]) -> list[Piece]:
    return [Piece(text=t, private=False, health=False, creator=thinking.NOBODY) for t in texts_of(case, names)]


def filtered(case: Case, names: tuple[Name, ...]) -> Filtered | NotSent:
    target = date.fromisoformat(case["zieltag"]) if case.get("geburtstag") else None
    return outgoing(
        case["lauf"],
        pieces_of(case, names),
        names=names,
        plain_words=(),
        asked_by=None,
        today=date.fromisoformat(case["heute"]),
        birthday=None if target is None else (target.day, target.month),
    )


def show(case: Case, names: tuple[Name, ...]) -> list[str]:
    lines = [f"{case['id']}, Lauf {case['lauf']}, heute {thinking.day_text(date.fromisoformat(case['heute']))}"]
    result = filtered(case, names)
    if isinstance(result, NotSent):
        return [*lines, f"  Es ginge nichts hinaus: {result.reason}"]
    lines += [f"  {number}  {text}" for number, text in enumerate(result.texts, 1)]
    lines += [f"  Alter: {', '.join(f'{who} {years}' for who, years in result.ages)}"] if result.ages else []
    lines += [f"  Geburtstag: {result.birthday}"] if result.birthday else []
    pieces = pieces_of(case, names)
    away = [piece.text for position, piece in enumerate(pieces) if position not in result.kept]
    lines += [f"  Weggelassen: {text}" for text in away]
    words = dict.fromkeys(word for _, word in result.unknown_words)
    return [*lines, f"  Versteckt, weil unbekannt: {', '.join(words) or 'nichts'}"]


# ---- with answers ----------------------------------------------------------------------------------------------------


def cost(tokens_in: int, tokens_out: int) -> float:
    return (tokens_in * PRICE_IN + tokens_out * PRICE_OUT) / 1_000_000


def most_it_can_cost(run: str, body: bytes) -> float:
    """A token has at least one byte, and no answer is longer than the run allows."""
    return REQUESTS * cost(len(body), RUN_SETTINGS[run].max_tokens)


class StopError(Exception):
    """No further call: the cap, a limit of the door, or Claude is off."""


class Answers:
    """Stands where `moss.thinking` asks Claude: an answer from the file, with a key file the missing ones for money.

    Before a call the file gets a line with the most it can cost, after it one with what it did cost. So a run that
    dies in between has paid the most, and the cap holds over all runs.
    """

    def __init__(self, path: Path, key_file: str | None) -> None:
        self.path, self.key_file = path, key_file
        self.door: tuple[Door, date] | None = None  # one for a process, open for one day
        self.case = ""
        self.stored: dict[str, dict[str, Any]] = {}
        self.costs: dict[int, float] = {}
        self.used: set[str] = set()
        self.missing = 0
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        for text in lines:
            try:
                line = json.loads(text)
            except ValueError:  # a run died while it wrote this one: the call was not made, or the line before has it
                continue
            self.costs[line["versuch"]] = line["usd"]
            if "antwort" in line:
                self.stored[line["anfrage"]] = line

    @property
    def spent(self) -> float:
        return sum(self.costs.values())

    def __call__(self, _: object, run: str, sent: Filtered, today: date) -> Answer | Failed:
        body = request_bytes(run, sent, today)
        key = hashlib.sha256(body).hexdigest()
        self.used.add(key)
        if (line := self.stored.get(key)) is not None:
            return Answer(line["antwort"], line["hinein"], line["heraus"])
        if self.key_file is None:
            self.missing += 1
            return Failed("answer")
        most = most_it_can_cost(run, body)
        if self.spent + most > CAP:
            raise StopError(f"der nächste Aufruf könnte die Summe über {CAP:.2f} USD heben")
        if self.door is None:
            self.door = measuring_door(self.key_file, print, today), today
        door, open_for = self.door
        if open_for != today:
            raise StopError("Ein Start fragt nur für einen Tag, und die nächste Lage hat einen anderen")
        line = {"versuch": max(self.costs, default=0) + 1, "anfrage": key, "lage": self.case, "lauf": run, "usd": most}
        self._write(line)
        start = time.monotonic()
        result = ask(door, run, sent, today)
        line["sekunden"] = round(time.monotonic() - start, 1)
        if isinstance(result, Failed):
            billed = result.reason in MAYBE_BILLED
            self._write(line | {"grund": result.reason, "usd": most if billed else 0.0})
            if not billed:
                raise StopError(f"die Tür hat nichts gesendet, Grund {result.reason}")
            return result
        line |= {"hinein": result.input_tokens, "heraus": result.output_tokens, "antwort": result.text}
        line["usd"] = cost(result.input_tokens, result.output_tokens)
        self._write(line)
        self.stored[key] = line
        return result

    def _write(self, line: dict[str, Any]) -> None:
        self.costs[line["versuch"]] = line["usd"]
        broken = self.path.exists() and self.path.read_bytes()[-1:] not in (b"", b"\n")
        with self.path.open("a", encoding="utf-8") as file:
            file.write("\n" * broken + json.dumps(line, ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())


def noon(today: date) -> int:
    return int(datetime(today.year, today.month, today.day, 12, tzinfo=scheduler.TZ).timestamp())


def fill(conn: sqlite3.Connection, case: Case, names: tuple[Name, ...]) -> int:
    """The family and the plans of one situation, stored the way moss stores them. Returns the parent who asks."""
    now = noon(date.fromisoformat(case["heute"]))
    parent = add_member(conn, "cli", "erika", "parent").id
    add_member(conn, "cli", "jonas", "parent")

    def keep(content: memory.Content, at: int = now) -> int:
        number = memory.propose(conn, content, created_by=parent, private=False, health=False, now=at)
        if number is None:
            raise ValueError("not stored")
        return number

    kinds: dict[str, Any] = {"person": "person", "tier": "animal", "einrichtung": "institution"}
    roles: dict[str, Any] = {"kind": "child", "elternteil": "parent", "verwandte": "relative", "": None}
    feet = case.get("fuesse")
    for n in names:
        sizes: tuple[Any, ...] = ()
        if feet and n.name.startswith(feet["wer"]):
            sizes = (feet["laenge_mm"], feet["breite_mm"], feet["groesse"], date.fromisoformat(feet["gemessen"]))
        fact = Fact(kinds[n.art], n.name, n.spitznamen, roles[n.rolle], n.geburtsdatum, *sizes)
        memory.activate(conn, parent, keep(fact), now)
    for text in case.get("umstaende", ()):
        memory.activate(conn, parent, keep(Fact("circumstance", text)), now)
    plans = list(case.get("vorhaben", ()))
    if case.get("notiz"):
        last_year = (date.fromisoformat(case["zieltag"]) - timedelta(days=364)).isoformat()
        about = {"titel": case["notiz_zu"], "anlass": case["notiz_zu"], "notiz": case["notiz"]}
        plans.append(about | {"stand": "erledigt", "tag": last_year, "schritte": []})
    for plan in plans:
        target = date.fromisoformat(plan["tag"])
        steps = [(s["text"], date.fromisoformat(s["tag"]), s["erledigt"]) for s in plan["schritte"]]
        steps = steps or [("Erledigen", target, plan["stand"] == "erledigt")]
        stored = tuple(Step(text, due, False, "open") for text, due, _ in steps)
        content = Plan(plan["titel"], "occasion", plan["anlass"], target, day(plan.get("bis")), True, "person", stored)
        at = min(now, noon(target))
        number = keep(content, at)
        if plan["stand"] == "abgelehnt":
            memory.reject(conn, parent, number, at)
        elif plan["stand"] != "vorgeschlagen":
            memory.activate(conn, parent, number, at)
            entry = memory.entry(conn, parent, number)
            numbered = entry.content.steps if entry and isinstance(entry.content, Plan) else ()
            for step, (_, _, done) in zip(numbered, steps, strict=True):
                if done and step.id is not None:
                    memory.change_step(conn, parent, step.id, "done", at)
            if plan["notiz"]:
                memory.set_note(conn, parent, number, plan["notiz"], health=False)
    return parent


def shown(conn: sqlite3.Connection, result: thinking.Result, head: str) -> list[str]:
    """What became of one run: every plan with its steps and questions, or the reason."""
    if result.cause is not None:
        return [f"  {head}: kein Vorschlag, Grund {result.cause}"]
    plans: list[tuple[memory.Viewer, int, str]] = [(m, n, ", nur für einen Elternteil") for m, n in result.private]
    if result.number is not None:
        plans.insert(0, (memory.SHARED, result.number, ""))
    lines = []
    for viewer, number, mark in plans:
        entry = memory.entry(conn, viewer, number)
        if entry is None or not isinstance(plan := entry.content, Plan):
            raise ValueError("a stored plan is gone")
        lines.append(f"  {head}: {plan.title}{mark}, {thinking.day_text(plan.target_on, plan.end_on)}")
        for step in plan.steps:
            lines.append(
                f"    {thinking.day_text(step.due_on)}, {'Frist' if step.due_fixed else 'Vorschlag'}: {step.text}"
            )
        lines += [f"    Frage: {question}" for question in plan.questions]
    lines += [f"    Warum jetzt: {result.why_now}"] if result.why_now else []
    away = (result.dropped_steps, result.dropped_questions, result.dropped_gifts)
    return [*lines, "    Weggefallen: {} Schritte, {} Fragen, {} Geschenkteile".format(*away)]


def play(case: Case, names: tuple[Name, ...], answers: Answers) -> list[str]:
    """One situation as moss would live it, in an empty store."""
    answers.case = case["id"]
    today = date.fromisoformat(case["heute"])
    calendar = [
        thinking.CalendarEntry(date.fromisoformat(e["tag"]), day(e["bis"]), e["titel"])
        for e in case.get("kalender", ())
    ]
    head = f"{case['id']}, Lauf {case['lauf']}, heute {thinking.day_text(today)}"
    with tempfile.TemporaryDirectory() as folder:
        conn = open_store(Path(folder) / "moss.db")
        try:
            parent = fill(conn, case, names)
            if case["lauf"] == "wochenausblick":
                return [head, *play_week(conn, calendar, noon(today), answers)]
            door: Any = answers  # `Answers` alone decides about a call, and asks its own door
            if case["herkunft"] == "kalender":
                event = thinking.Event(date.fromisoformat(case["zieltag"]), None, case["titel"])
                result = thinking.think_pick(conn, door, event, calendar, noon(today))
            else:
                origin: Any = ORIGINS[case["herkunft"]]
                order = thinking.Order(case["text"], origin, day(case["zieltag"]), False)
                result = thinking.think(conn, door, order, calendar, asked_by=parent, now=noon(today))
            return [head, *shown(conn, result, "Vorschlag")]
        finally:
            conn.close()


def play_week(
    conn: sqlite3.Connection, calendar: Sequence[thinking.CalendarEntry], now: int, answers: Answers
) -> list[str]:
    """The whole week. Every pick is thought through, not only three: here the answers are measured, not the limit."""
    door: Any = answers
    week = thinking.outlook(conn, calendar, now)
    lines, rest, blocks = [], list(week.rest), list(week.blocks)
    picks: list[thinking.Pick] = list(week.birthdays)
    while blocks:
        one = thinking.judge(conn, door, blocks.pop(0), calendar, now)
        blocks = [*one.halves, *blocks]
        lines.append(f"  Auswahl: {one.cause or 'ok'}, ergänzt {one.added}, ignoriert {one.ignored}")
        lines += [f"    vorbereiten: {event.title}" for event in one.prepare]
        lines += [f"    Idee: {idea.title}" for idea in one.ideas if idea.gift is None]
        rest += one.rest
        picks += [*one.prepare, *one.ideas]
    for pick in sorted(picks, key=lambda p: p.day):
        judged = thinking.Judged(ideas=(pick,)) if isinstance(pick, thinking.Idea) else thinking.Judged(prepare=(pick,))
        choice = thinking.choose(conn, thinking.Week((), (), ()), [judged])  # is there a parent it may be shown to?
        rest += choice.rest
        for chosen in choice.picks:
            lines += shown(conn, thinking.think_pick(conn, door, chosen, calendar, now), chosen.title)
    return [*lines, *(f"  Ohne Vorschlag: {left.title}, Grund {left.reason}" for left in rest)]


def with_answers(cases: list[Case], names: tuple[Name, ...], key_file: str | None) -> int:
    if key_file is None:
        return run_cases(cases, names, None)
    with ANSWERS.open("a", encoding="utf-8") as lock:  # held until this run ends, also if it dies
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:  # two runs would each count the costs of one
            print("Es läuft schon ein echter Lauf. Warte, bis er fertig ist.", file=sys.stderr)
            return 1
        return run_cases(sorted(cases, key=lambda case: str(case["heute"])), names, key_file)  # few starts


def run_cases(cases: list[Case], names: tuple[Name, ...], key_file: str | None) -> int:
    answers = Answers(ANSWERS, key_file)
    before, stopped = thinking._ask_claude, ""
    thinking._ask_claude = answers
    try:
        for case in cases:
            print("\n".join(play(case, names, answers)) + "\n")
    except StopError as error:
        stopped = str(error)
    finally:
        thinking._ask_claude = before
    ours = {case["id"] for case in cases}
    old = [key for key, line in answers.stored.items() if line["lage"] in ours and key not in answers.used]
    if old and not stopped:
        print(f"Veraltet: {len(old)} gespeicherte Antworten gehören zu einer Anfrage, die es so nicht mehr gibt.")
    if answers.missing:
        print(f"Ohne gespeicherte Antwort: {answers.missing} Anfragen.")
    print(f"Bisher ausgegeben: {answers.spent:.2f} von {CAP:.2f} USD.")
    if stopped:
        print(f"Angehalten: {stopped}. Derselbe Befehl setzt fort.")
    return 1 if stopped or answers.missing else 0


def main(arguments: list[str]) -> int:
    arguments = list(arguments)
    option = arguments.pop(0) if arguments and arguments[0] in ("--stored", "--real") else ""
    key_file = arguments.pop(0) if option == "--real" and arguments else None
    if (option == "--real" and key_file is None) or any(a.startswith("-") for a in (key_file or "", *arguments)):
        print("Aufruf: thinking_cases.py [--stored | --real PFAD_DER_SCHLUESSELDATEI] [LAGE ...]", file=sys.stderr)
        return 2
    names, cases = load()
    if set(arguments) - {case["id"] for case in cases}:
        print(f"Unbekannte Lage. Es gibt: {', '.join(case['id'] for case in cases)}", file=sys.stderr)
        return 2
    if option:
        return with_answers([c for c in cases if not arguments or c["id"] in arguments], names, key_file)
    for case in cases:
        if not arguments or case["id"] in arguments:
            print("\n".join(show(case, names)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
