"""The two Sundays of the first weeks with moss, and what comes of the answers (part W9-2).

- On the first Sunday moss asks each parent three things, below their weekly briefing and one after the other: too
  much or too little, too early or too late, what was missing. On the second one it says how it has understood them.
  The rules for an open question are those of `settling`.
- How many proposals a parent reads in full is theirs alone (`agenda.most_new`). The lead of new steps is for both
  (`keep.lead`). What was missing is kept for the writer and changes nothing.
- Who takes care of what is only a word in a line of a briefing, ", meist Jonas" (`usually`). It changes no owner and no
  receiver, and nothing of it goes to Claude. Nobody learns an answer of the other before `_together` allows it.
- `Einspielen` shows the overview at any time, `Einspielen neu` begins again, for this parent alone.
"""

import itertools
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final, Literal

from moss import agenda, auth, brain, chat_plans, family, keep, memory, scheduler, settling, thinking
from moss.agenda import Item
from moss.cli_text import quote
from moss.memory import Fact
from moss.scheduler import TZ
from moss.settling import Before, Reply, Topic, Who

ORDER: Final[tuple[Topic, ...]] = ("amount", "lead", "missing")
OVERVIEW: Final = range(2, 6)  # the Sundays on which it may come: the second one, or a later one if that was missed
WAIT: Final = timedelta(days=7)  # so long an answer waits for that of the other parent
MOST_MISSING: Final = 500  # characters, as the store takes them
MOST_RULES: Final = 5
MOST_WORDS: Final = 12  # a longer message is more than "zu viel, weil ..."

FIRST_TEXT: Final = "Bis zu drei kurze Fragen zu mir, eine nach der anderen. {question}"
AMOUNT_TEXT: Final = (
    "Gut. Ab dem nächsten Wochenbriefing {amount}. Fristen und deine Erinnerungen kommen weiter alle. "
    "Ändern: Vorschläge: {back}"
)
AMOUNT_ENDS: Final = {1: "Weniger als ein Vorschlag geht nicht. ", 5: "Mehr als fünf gehen nicht. "}
LEAD_TEXT: Final = (
    "Gut, neue Schritte ohne festen Tag {lead}. Was schon geplant ist, bleibt. Das gilt für euch beide, "
    "aber nur, solange ihr nichts Verschiedenes sagt. Ändern: Vorlauf: {back}"
)
MISSING_TEXT: Final = (
    "Danke, das hebe ich für dich auf: {said}. Von selbst ändere ich daran nichts. Du findest es unter: Einspielen"
)
MISSING_LONG_TEXT: Final = "Das ist mir zu lang. Schreib es bitte kürzer, bis 500 Zeichen, so: Gefehlt: …"
NOTHING_MISSING_TEXT: Final = "Gut, dann fehlte nichts."
AGAIN_TEXT: Final = (
    "Gut, wir fangen noch einmal an. Das gilt nur für dich. Ab morgen kommt dein Briefing wieder zwei Wochen lang "
    "jeden Tag, meist mit einer Frage. Was du dazu gesagt hast, wer sich worum kümmert, habe ich gelöscht. Alles "
    "andere bleibt, bis du es änderst."
)

_IN_FULL: Final = {
    1: "stelle ich dir nur einen meiner Vorschläge ausführlich vor, die anderen nur mit Titel",
    3: "stelle ich dir bis zu drei meiner Vorschläge ausführlich vor, die anderen nur mit Titel",
    5: "stelle ich dir bis zu fünf meiner Vorschläge ausführlich vor, die anderen nur mit Titel",
}
_LEAD: Final = {
    1: "lege ich früher, je nach Anlass drei Tage oder eine Woche",
    0: "lege ich so, wie es für den Anlass passt",
    -1: "lege ich später, je nach Anlass drei Tage oder eine Woche",
}
_LEAD_IS: Final = {1: "Neue Schritte früher", 0: "Neue Schritte wie am Anfang", -1: "Neue Schritte später"}
_AT: Final[dict[Topic, str]] = {
    "school": "Bei Kita und Schule",
    "birthdays": "Bei Geburtstagen",
    "shopping": "Beim Einkauf",
    "household": "Beim Haushalt",
    "animals": "Bei euren Tieren",
    "dates": "Bei den Terminen der Kinder",
}
# In the form of `chat_plans.key`, with one blank between the words
_LESS: Final = re.compile(r"(?:(?:viel|etwas|eher|ein bisschen) )*(?:zu viele?|weniger)\b")
_MORE: Final = re.compile(r"(?:(?:viel|etwas|eher|ein bisschen) )*(?:zu wenige?|mehr)\b")
_LATER: Final = re.compile(
    r"(?:(?:viel|etwas|eher|meist|oft|ein bisschen) )*(?:zu frueh|spaeter)\b"
)  # too early: later
_EARLIER: Final = re.compile(r"(?:(?:viel|etwas|eher|meist|oft|ein bisschen) )*(?:zu spaet|frueher)\b")
_RIGHT: Final = re.compile(
    r"(?:(?:das|es|ist|war|alles|so|genau|gerade) )*(?:passt|gepasst|richtig|gut|genug|perfekt|in ordnung|bleibt"
    r"|weder noch)(?: (?:so|alles|genau|war|es|wie bisher))*"
)
_STEPS: Final[dict[Topic, dict[int, re.Pattern[str]]]] = {
    "amount": {-1: _LESS, 0: _RIGHT, 1: _MORE},
    "lead": {-1: _LATER, 0: _RIGHT, 1: _EARLIER},
}
_ANSWERS: Final[dict[Topic, dict[int, str]]] = {
    "amount": {-1: "less", 0: "right", 1: "more"},
    "lead": {-1: "later", 0: "right", 1: "earlier"},
}
_SETTING: Final = re.compile(r"\W*(?:bitte )?(?P<what>vorschlaege|vorlauf) (?P<said>.+)")
_TURNED: Final = re.compile(r"\W*(?:bitte )?(?P<said>weniger|mehr|spaeter|frueher) (?P<what>vorschlaege|vorlauf)")
_BEFORE: Final = frozenset(
    "ja nein na naja also es das die mir war waren ist sind hat kommen kommt vorschlaege".split()
)
_COUNTS: Final = {"1": 1, "einen": 1, "eins": 1, "3": 3, "drei": 3, "5": 5, "fuenf": 5}
_MISSED: Final = re.compile(
    r"\s*(?:bitte\s+)?gefehlt(?:\s+hat(?:\s+mir)?)?\s*:\s*(?P<said>.+)", re.IGNORECASE | re.DOTALL
)
_OVERVIEW: Final = re.compile(
    r"(?:bitte )?(?:zeig )?einspielen(?P<again> (?:bitte )?(?:neu(?: starten)?|noch einmal|nochmal|von vorne?))?"
    r"(?: bitte)?"
)


# ---- the evening of a weekly briefing ----------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Due:
    """A message of its own. `sent` notes it once it is out."""

    text: str
    sent: Callable[[], None]


def due(conn: sqlite3.Connection, member_id: int, now: int) -> Due | None:
    """What this parent gets below the weekly briefing that has just gone out."""
    today = datetime.fromtimestamp(now, TZ).date()
    number, asked = settling.sunday_number(conn, member_id, today), settling._asked(conn, member_id)
    if number is None:
        return None
    if number == 1:
        topic = _next(conn, member_id)
        if topic is None:
            return None
        text = settling._text(conn, member_id, topic, now)
        text = FIRST_TEXT.format(question=text) if not any(one in asked for one in ORDER) else text
        return Due(text, lambda: settling._put(conn, member_id, topic, now))
    if number not in OVERVIEW or _overview_on(conn, member_id) is not None:
        return None
    # what was asked a week ago and has no answer comes this second time, and nothing new
    again = next((one for one in ORDER if one in asked and asked[one].state == "open"), None)
    again = again if again is not None and asked[again].tries < settling.MOST else None
    text = overview(conn, member_id, now)
    if again is not None:
        text += f"\n\nEine Frage ist noch offen. {settling._text(conn, member_id, again, now)}"

    def sent() -> None:
        conn.execute("UPDATE settling SET summed_up_on = ? WHERE member_id = ?", (today.isoformat(), member_id))
        if again is not None:
            settling._put(conn, member_id, again, now)

    return Due(text, sent)


def _next(conn: sqlite3.Connection, member_id: int) -> Topic | None:
    """The next one of the three. None while one is open: only its answer brings the one after it."""
    asked = settling._asked(conn, member_id)
    if any(one in asked and asked[one].state == "open" for one in ORDER):
        return None
    return next((one for one in ORDER if one not in asked), None)


def _overview_on(conn: sqlite3.Connection, member_id: int) -> date | None:
    """The day on which this parent got the overview."""
    row = conn.execute("SELECT summed_up_on FROM settling WHERE member_id = ?", (member_id,)).fetchone()
    return None if row is None or row[0] is None else date.fromisoformat(row[0])


# ---- a message ---------------------------------------------------------------------------------------------------


def answer(conn: sqlite3.Connection, member_id: int, typed: str, now: int, was: Before) -> Reply | None:
    """`settling.take`, with the questions of a Sunday and the commands of this file before it."""
    text = " ".join(chat_plans._words(typed))
    is_command = any((_OVERVIEW.fullmatch(text), _MISSED.fullmatch(typed), _TURNED.match(text), _SETTING.match(text)))
    if was.topic not in ORDER and not is_command:
        return settling.take(conn, member_id, typed, now, was)
    with memory._transaction(conn):
        said = _command(conn, member_id, typed, text, now)
        if said is None and was.topic in _STEPS and (step := _step(was.topic, text)) is not None:
            said = _take(conn, member_id, was.topic, step, now)
        if said is None and was.topic == "missing" and text in settling._NOTHING:
            settling._settle(conn, member_id, "missing", now)
            said = Reply(NOTHING_MISSING_TEXT)
    return settling.take(conn, member_id, typed, now, was) if said is None else said


def _command(conn: sqlite3.Connection, member_id: int, typed: str, text: str, now: int) -> Reply | None:
    """`Einspielen`, `Vorschläge: weniger`, `Vorlauf: später`, `Gefehlt: ...`: at any time, whatever is asked."""
    if "?" in typed:
        return None
    if (shown := _OVERVIEW.fullmatch(text)) is not None:
        return Reply(overview(conn, member_id, now)) if shown["again"] is None else _begin_again(conn, member_id, now)
    if (missed := _MISSED.fullmatch(typed)) is not None:
        return _take_missing(conn, member_id, missed["said"], now)
    found = _TURNED.fullmatch(text) or _SETTING.fullmatch(text)
    if found is None:
        return None
    topic: Topic = "lead" if found["what"] == "vorlauf" else "amount"
    if topic == "amount" and found["said"] in _COUNTS:
        return _take_amount(conn, member_id, _COUNTS[found["said"]], now)
    word = found["said"]
    if topic == "lead":  # "mehr Vorlauf"
        word = {"mehr": "frueher", "weniger": "spaeter"}.get(word, word)
    for step, form in _STEPS[topic].items():
        if form.fullmatch(word):
            return _take(conn, member_id, topic, step, now)
    return None


def _step(topic: Topic, text: str) -> int | None:
    """The answer to the open question: it begins with it, a reason may follow. "später" alone puts the question off."""
    words = text.split()
    if len(words) > MOST_WORDS or any(word.isdecimal() for word in words):
        return None
    if {*words} <= settling._LATER | settling._AROUND_LATER:
        return None
    text = " ".join(itertools.dropwhile(lambda w: w in _BEFORE, (w for w in words if w not in chat_plans._PARTICLES)))
    for step, form in _STEPS[topic].items():
        if form.fullmatch(text) if step == 0 else form.match(text):
            return step
    return None


def _take(conn: sqlite3.Connection, member_id: int, topic: Topic, step: int, now: int) -> Reply:
    if topic == "amount":
        return _take_amount(conn, member_id, agenda.most_new(conn, member_id) + 2 * step, now, step)
    old = _own_lead(conn, member_id)
    new = max(-1, min(1, old + step))
    conn.execute("UPDATE settling SET lead = ? WHERE member_id = ?", (new, member_id))
    _note(conn, member_id, "lead", step, now)
    back = "früher" if new < old or new == -1 else "später"
    return Reply(LEAD_TEXT.format(lead=_LEAD[new], back=back), f"Vorlauf: {back}" if new != old else None)


def _take_amount(conn: sqlite3.Connection, member_id: int, wanted: int, now: int, step: int | None = None) -> Reply:
    old = agenda.most_new(conn, member_id)
    new = max(1, min(5, wanted))
    conn.execute("UPDATE settling SET most_new = ? WHERE member_id = ?", (new, member_id))
    _note(conn, member_id, "amount", (new > old) - (new < old) if step is None else step, now)
    end = AMOUNT_ENDS[new] if wanted != new else ""
    text = AMOUNT_TEXT.format(amount=_IN_FULL[new], back="mehr" if new < old or new == 1 else "weniger")
    return Reply(end + text, f"Vorschläge: {old}" if new != old else None)


def _note(conn: sqlite3.Connection, member_id: int, topic: Topic, step: int, now: int) -> None:
    settling._settle(conn, member_id, topic, now, answer=_ANSWERS[topic][step])
    memory.end_undo(conn, member_id)


def _take_missing(conn: sqlite3.Connection, member_id: int, said: str, now: int) -> Reply:
    said = " ".join(said.split())
    if len(said) > MOST_MISSING:
        return Reply(MISSING_LONG_TEXT)
    settling._settle(conn, member_id, "missing", now, answer=said)
    memory.end_undo(conn, member_id)
    return Reply(MISSING_TEXT.format(said=quote(said)))


def _begin_again(conn: sqlite3.Connection, member_id: int, now: int) -> Reply:
    """From today on it is the first day of this parent once more. What moss knows of the family, and whether it may
    count, is not asked again. The beginning is the start of the day: a lost answer takes back a beginning of now."""
    conn.execute(
        "DELETE FROM settling_question WHERE member_id = ? AND topic NOT IN ('family', 'head', 'counts')", (member_id,)
    )
    for topic in ("family", "head", "counts"):
        settling._settle(conn, member_id, topic, now)
    conn.execute(
        "UPDATE settling SET begun_at = ?, summed_up_on = NULL WHERE member_id = ?",
        (settling._day_start(now), member_id),
    )
    memory.end_undo(conn, member_id)
    return Reply(AGAIN_TEXT)


def not_understood(conn: sqlite3.Connection, member_id: int, text: str, now: int, was: Before) -> str | None:
    """`settling.not_understood`, but whatever no code knows is the answer to "Was hat dir gefehlt?"."""
    if was.topic != "missing":
        return settling.not_understood(conn, member_id, text, now, was)
    if brain.by_code(text, datetime.fromtimestamp(now, TZ)) != brain.NoReminder():
        return None
    is_wish = re.match(r"(?:mehr|weniger) \w", " ".join(chat_plans._words(text))) is not None  # "Mehr Ideen"
    if not is_wish and not settling._has_a_thing(conn, member_id, text):
        return settling._again(conn, member_id, "missing", now)
    with memory._transaction(conn):
        return _take_missing(conn, member_id, text, now).text


def go_on(conn: sqlite3.Connection, member_id: int, typed: str, now: int, was: Before, *, asks: bool) -> str | None:
    """`settling.go_on`, and on the first Sunday the next of its questions, below the answer to the one before it."""
    if was.topic not in ORDER:
        return settling.go_on(conn, member_id, typed, now, was, asks=asks)
    today, asked = datetime.fromtimestamp(now, TZ).date(), settling._asked(conn, member_id)
    is_evening = asked[was.topic].at >= settling._day_start(now)  # on Monday the briefing asks again
    if asks or not is_evening or settling.sunday_number(conn, member_id, today) != 1:
        return None
    topic = _next(conn, member_id)
    if topic is None:
        return None
    with memory._transaction(conn):
        settling._put(conn, member_id, topic, now)
    return settling._text(conn, member_id, topic, now)


# ---- who takes care of what --------------------------------------------------------------------------------------

Together = Literal["me", "other", "both", "turns", "mixed", "apart"]


def _said(conn: sqlite3.Connection, member_id: int) -> dict[Topic, Who]:
    marks = ", ".join("?" * len(settling._AREAS))
    rows = conn.execute(
        f"SELECT topic, answer FROM settling_question WHERE member_id = ? AND topic IN ({marks}) "  # noqa: S608
        "AND answer IS NOT NULL",
        (member_id, *settling._AREAS),
    )
    return dict(rows.fetchall())


def _is_out(conn: sqlite3.Connection, one: int, other: int, today: date) -> bool:
    """May an answer that only `one` has given be seen? From their overview on, but the other parent has a week more
    if they have begun and have no overview yet."""
    day = _overview_on(conn, one)
    if day is None:
        return False
    is_done = settling.first_day(conn, other) is None or _overview_on(conn, other) is not None
    return is_done or not day <= today < day + WAIT


def _together(conn: sqlite3.Connection, viewer: int, today: date) -> dict[Topic, Together]:
    """What both have said, in the words of this parent: the one place that joins the answers and that decides who may
    know of them. "ich" and "der andere" are the same answer, twice "ich" is not."""
    other = keep.other_parent(conn, viewer)
    if other is None:
        return {}
    mine, theirs = _said(conn, viewer), _said(conn, other)
    turned: dict[Who, Who] = {"me": "other", "other": "me", "both": "both", "turns": "turns"}
    found: dict[Topic, Together] = {}
    for topic in settling._AREAS:
        own, others = mine.get(topic), theirs.get(topic)
        if own is not None and others is not None:
            seen = turned[others]
            if own == seen:
                found[topic] = own
            else:
                found[topic] = "apart" if {own, seen} == {"me", "other"} else "mixed"
        elif own is not None and _is_out(conn, viewer, other, today):
            found[topic] = own
        elif others is not None and _is_out(conn, other, viewer, today):
            found[topic] = turned[others]
    return found


# One word is enough, in the form of `chat_plans.key`. Two areas in one line are none.
_AREA_OF: Final[dict[Topic, re.Pattern[str]]] = {
    "school": re.compile(
        r"kita\w*|kindergarten\w*|(?:grund|vor)?schule|schul(?!ter|d|ung)\w+|hort|lehrer\w*|erzieher\w*|elternabend\w*"
        r"|turnbeutel|hausaufgaben?|zeugnis\w*|klassen\w+"
    ),
    "birthdays": re.compile(r"\w*geburtstag\w*|\w*geschenk\w*"),
    "shopping": re.compile(r"einkauf\w*|einkaeufe|wocheneinkauf|supermarkt"),
    "household": re.compile(
        r"\w*muell(?!er)\w*|\w*tonnen?|gelbe[rn]?sack|altglas|altpapier|haushalt|putzen|staubsaugen|waesche|abwasch"
        r"|spuelmaschine|waschmaschine"
    ),
    "animals": re.compile(r"hund(?!ert)\w*|katzen?\w*|haustiere?|tierarzt\w*|\w*futter|\w*streu|aquarium|stall"),
    "dates": re.compile(r"kinderarzt\w*|kinderaerztin|schwimmkurs|musikschule|kinderturnen"),
}


def _area(item: Item, pets: frozenset[str]) -> Topic | None:
    """The fixed rule, by the words of the line and of its plan. In doubt none."""
    if item.checkup:
        return "dates"
    words = {*chat_plans._words(f"{item.text} {item.title or ''}")}
    found = [topic for topic, form in _AREA_OF.items() if any(map(form.fullmatch, words))]
    if words & pets and "animals" not in found:
        found.append("animals")
    if not found and item.kind == "stock":
        return "shopping"
    return found[0] if len(found) == 1 else None


def usually(conn: sqlite3.Connection, viewer: int, item: Item, today: date) -> str:
    """ ", meist Jonas" behind a line of a briefing, or "". Not beside an owner, nothing that is private, nothing that
    may be about a present for a parent or their day."""
    if item.owner not in (None, "open") or item.ordered is not None:
        return ""
    who = {topic: one for topic, one in _together(conn, viewer, today).items() if one in ("me", "other")}
    if not who:
        return ""
    if item.kind == "step":
        step = memory.find_step(conn, viewer, item.number)
        entry = None if step is None else step[0]
    else:
        entry = memory.entry(conn, viewer, item.number)
    if entry is None or entry.private:
        return ""
    names = family.for_filter(conn, viewer)[0]
    pets = frozenset(
        chat_plans.key(form)
        for name in memory.names(conn)
        if name.kind == "animal"
        for form in (name.name, *name.nicknames)
    )
    topic = _area(item, pets)
    texts = (item.title or "", item.text)
    if topic not in who or thinking.gift_for(texts, names) is not None or thinking.Reader(names).read(*texts).parents():
        return ""
    return ", meist du" if who[topic] == "me" else f", meist {settling._other_name(conn, viewer)}"


# ---- the overview ------------------------------------------------------------------------------------------------


def _own_lead(conn: sqlite3.Connection, member_id: int) -> int:
    row = conn.execute("SELECT lead FROM settling WHERE member_id = ?", (member_id,)).fetchone()
    return 0 if row is None or row[0] is None else row[0]


def overview(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    """How moss has understood this parent. Who takes care of what and the rules are for both, all else is only theirs:
    nothing here tells what the other one has set."""
    today = datetime.fromtimestamp(now, TZ).date()
    lines = ["So habe ich euch verstanden. Hinter jeder Zeile steht, wie du sie änderst."]
    shared = [*_area_lines(conn, member_id, today), *_rule_lines(conn)]
    if shared:
        lines += ["", "Für euch beide:", *shared]
    morning = scheduler.morning_on(conn, member_id, today + timedelta(days=1))
    amount, lead = agenda.most_new(conn, member_id), _own_lead(conn, member_id)
    full = {1: "einer", 3: "bis zu drei", 5: "bis zu fünf"}[amount]
    lines += [
        "",
        "Nur für dich:",
        f"Morgenbriefing um {morning:%H:%M} Uhr. Ändern: Briefing um {'8' if morning.hour != 8 else '7'}",
        f"Neue Vorschläge ausführlich: {full}. Ändern: Vorschläge: {'mehr' if amount == 1 else 'weniger'}",
        f"{_LEAD_IS[lead]}. Ändern: Vorlauf: {'früher' if lead < 0 else 'später'}",
    ]
    missing = conn.execute(
        "SELECT answer FROM settling_question WHERE member_id = ? AND topic = 'missing' AND answer IS NOT NULL",
        (member_id,),
    ).fetchone()
    if missing is not None:
        lines.append(f"Gefehlt hat dir: {quote(missing[0])}. Ändern: Gefehlt: …")
    return "\n".join([*lines, "", "Alle Fragen noch einmal: Einspielen neu"])


def _area_lines(conn: sqlite3.Connection, member_id: int, today: date) -> list[str]:
    if sum(auth.parents(conn).values()) < 2:
        return []
    known, own = _together(conn, member_id, today), _said(conn, member_id)
    name = settling._other_name(conn, member_id, "der andere Elternteil")
    who: dict[Together, str] = {
        **{one: text.format(name=name) for one, text in settling._NOTED.items()},
        "mixed": "nicht nur einer von euch",
    }
    lines, unsaid = [], []
    for topic, area in settling._AREAS.items():
        area = area.removeprefix("die ").removeprefix("eure ")
        word = area.split()[0]
        if known.get(topic) == "apart":
            lines.append(f"{_AT[topic]} seht ihr das verschieden, klärt es kurz. Ändern: {word}: beide")
        elif topic in known or topic in own:  # their own answer they may always read
            seen = known.get(topic) or own[topic]
            lines.append(f"{area}: {who[seen]}. Ändern: {word}: {'ich' if seen == 'both' else 'beide'}")
        elif settling._is_there(conn, member_id, topic):
            unsaid.append(word)
    if unsaid:
        named = ", ".join(unsaid)
        lines.append(f"Von dir weiß ich noch nicht, wer sich meist kümmert: {named}. Schreib: {unsaid[0]}: ich")
    return lines


def _rule_lines(conn: sqlite3.Connection) -> list[str]:
    """Only what both may read, and only what holds."""
    found = [memory.entry(conn, memory.SHARED, number) for number in sorted(memory.rules(conn, memory.SHARED))]
    rules = [one for one in found if one is not None and one.status == "active" and isinstance(one.content, Fact)]
    lines = [f"Regel: {quote(memory.label(one.content))}. Weg damit: Vergiss {one.id}" for one in rules[:MOST_RULES]]
    return lines + (["Alle Regeln: Welche Regeln haben wir?"] if len(rules) > MOST_RULES else [])
