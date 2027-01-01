"""The two Sundays of the first weeks with moss, and what comes of the answers (part W9-2).

- On the first Sunday moss asks each parent three things, below their weekly briefing and one after the other: too
  much or too little, too early or too late, what was missing. On the evening after the second one it says how it has
  understood them. The rules for an open question are those of `settling`.
- What has no place in the weekly briefing comes on a morning after it: `after_week` and `about_words`.
- How many proposals the weekly briefing names is a parent's own choice (`agenda.most_new`). The lead of new steps is
  for both (`keep.lead`). What was missing is kept for the writer and changes nothing.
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
from typing import Final, Literal, get_args

from moss import (
    agenda,
    auth,
    brain,
    briefing,
    chat_plans,
    confirm,
    family,
    keep,
    memory,
    pilot,
    scheduler,
    settling,
    structure,
    thinking,
)
from moss.agenda import Item
from moss.briefing import Line, Part
from moss.cli_text import quote
from moss.memory import Fact, Word
from moss.scheduler import TZ
from moss.settling import Before, Reply, Topic, Who

ORDER: Final[tuple[Topic, ...]] = ("amount", "lead", "missing")
SUNDAYS: Final = range(1, 6)  # the questions on the first one that is not missed, the overview on the next one
WAIT: Final = timedelta(days=7)  # so long an answer waits for that of the other parent
MOST_MISSING: Final = 500  # characters, as the store takes them
MOST_RULES: Final = 5
MOST_WORDS: Final = 12  # a longer message is more than "zu viel, weil ..."

FIRST_TEXT: Final = "Bis zu drei kurze Fragen, eine nach der anderen. {question}"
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
NOT_SENT_TEXT: Final = (
    "Das ging nicht an Claude. Hat es dir gefehlt? Dann schreib davor: Gefehlt: … Meinst du "
    "etwas anderes, sag es mir bitte noch einmal."
)
ONE_BY_ONE_TEXT: Final = "Davon ist noch nichts übernommen. Schick es mir bitte einzeln: {parts}"
MISSING_EMPTY_TEXT: Final = "Schreib es bitte gleich dahinter, zum Beispiel: Gefehlt: ein Hinweis auf die Ferien"
MISSING_LONG_TEXT: Final = "Das ist mir zu lang. Schreib es bitte kürzer, bis 500 Zeichen: Gefehlt: …"
NOTHING_MISSING_TEXT: Final = "Gut, dann fehlte nichts."
AGAIN_TEXT: Final = (
    "Gut, wir fangen noch einmal an, nur für dich. Ab morgen kommt dein Briefing wieder zwei "
    "Wochen lang jeden Tag, meist mit einer Frage. Was du dazu gesagt hast, wer sich worum "
    "kümmert, habe ich gelöscht. Alles andere bleibt, bis du es änderst."
)

_NAMED: Final = {
    1: "nenne ich dir nur einen Vorschlag und dazu, was dringend ist, von den anderen nur die Zahl",
    3: "nenne ich dir bis zu drei Vorschläge, von den anderen nur die Zahl",
    5: "nenne ich dir bis zu fünf Vorschläge, von den anderen nur die Zahl",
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
_OFFERED: Final = re.compile(
    r"(?:(?:ja|nein|danke|das|es|war|ist|alles|so|eher|viel|etwas) )*(?:passt|gepasst|zu (?:viel|wenig|frueh|spaet))"
    r"(?: (?:so|alles|danke|fuer mich))*"
)
# On the evening of the questions nobody means anything else by it, whatever moss has shown or asked since
_ALONE: Final = re.compile(
    r"(?:(?:danke|das|es|war|ist|alles|so|eher|viel|etwas) )*zu (?:viel|wenig|frueh|spaet)(?: (?:danke|fuer mich))?"
)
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
    r"\W*(?:bitte\s+)?(?:(?:es\s+)?hat\s+)?gefehlt\b(?:\s+(?:hat|haben)\b)?(?:\s+(?:mir|uns)\b)?[\s:,;–-]*(?P<said>.*)",
    re.IGNORECASE | re.DOTALL,
)
_I_MISSED: Final = re.compile(
    r"\W*(?:(?:was|es)\s+)?(?:(?:mir|uns)\s+(?:(?:hat|haben)\b.*)?|(?:hat|haben)\s+(?:mir|uns)\b.*)\bgefehlt\b.*",
    re.IGNORECASE | re.DOTALL,
)
_NOTHING: Final = frozenset(
    "nichts nix noe nee ne nein passt gut super top perfekt prima bestens toll wunschlos".split()
)
_AROUND_NOTHING: Final = chat_plans._PARTICLES | frozenset(
    """alles so mir uns faellt ein gerade eigentlich wirklich war ist es das hat gefehlt bisher im moment gar ganz schon
    sonst und dir ich wuesste weiter fehlt gluecklich bin""".split()
)
# Behind the word of an answer: its end, a reason, or only these. "mehr Milch kaufen" is no answer
_PIECE: Final = re.compile(r"\w+|[^\w\s]")
_REASON: Final = frozenset("weil aber und denn ich da wegen als".split())
_AROUND_STEP: Final = frozenset(
    """manchmal meistens meist leider oft immer eher etwas fuer mich mir uns auf einmal davon vorschlaege vorschlaegen
    ideen schritte gewesen war waren es das so alles insgesamt diese woche wochen waere besser schoen bisher
    ehrlich gesagt eigentlich noch""".split()
)
_OVERVIEW: Final = re.compile(
    r"(?:bitte )?einspielen(?P<again> (?:bitte )?neu(?: starten)?)(?: bitte)?"
    r"|(?:bitte )?(?:zeige? )?(?:mir )?einspielen(?: (?:noch einmal|nochmal|zeigen?|von vorne?))?(?: bitte)?"
)


# ---- the mornings after a weekly briefing ------------------------------------------------------------------------

MAX_WORDS: Final = 5  # unknown words in one question
_WORDS_FROM: Final = 3  # Wednesday
_SATURDAY: Final = 6


def _week_of(conn: sqlite3.Connection, member_id: int, today: date) -> date | None:
    """The day on which the weekly briefing of this week went out to this parent."""
    sent = memory.marker(conn, f"weekly-{member_id}")
    day = None if sent is None else date.fromisoformat(sent)
    return day if day is not None and settling.sunday_of(today) <= day <= today else None


def after_week(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """Once a week, on the first morning that has no other question: what was useful, and above it the line that the
    weekly briefing has left for it. `nützlich` counts for the week of that briefing (`chat_family`)."""
    day, sunday = _week_of(conn, member_id, today), settling.sunday_of(today)
    if day is None or day == today or memory.noted(conn, member_id, "weekly", 0, sunday):
        return None
    later = briefing.stored_lines(keep.later(conn, member_id, sunday))
    found = [Line(text) for text in (_figures(conn, now, sunday), briefing.USEFUL_TEXT) if text]

    def sent(shown: tuple[int, ...]) -> None:
        memory.claim_notice(conn, member_id, "weekly", 0, sunday, counts=False, now=now)
        keep.clear_later(conn, member_id)

    return Part(None, (*later, *found), sends=True, sent=sent)


def _figures(conn: sqlite3.Connection, now: int, sunday: date) -> str:
    """The sums of the week that is over. Without any request to Claude there is no line about its cost."""
    text = pilot.summary(conn, now, sunday).replace("diese Woche", "letzte Woche")
    year, week, _ = sunday.isocalendar()
    used = conn.execute(
        "SELECT 1 FROM pilot_count WHERE week = ? AND what IN ('tokens_in', 'tokens_out') AND n > 0",
        (f"{year:04}-{week:02}",),
    ).fetchone()
    return text if used is not None else "\n".join(line for line in text.splitlines() if "gekostet" not in line)


def about_words(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """Once a week, from Wednesday on: the unknown words this person was not asked about yet, neither here nor in the
    chat. On Saturday it is worth a briefing of its own."""
    if today.isoweekday() == 7 or today.isoweekday() < _WORDS_FROM or _week_of(conn, member_id, today) is None:
        return None
    asked, words = memory.marks(conn, member_id, "asked"), []
    for status in get_args(memory.Status):
        for entry in memory.entries(conn, member_id, "word", status):
            if entry.id in asked:
                if date.fromisoformat(asked[entry.id]) > settling.sunday_of(today):
                    return None
            elif isinstance(entry.content, Word) and memory.is_open(entry, now) and entry.asked_again_at is None:
                words.append((entry.id, quote(entry.content.word)))
    words = words[:MAX_WORDS]
    if not words:
        return None
    n = words[0][0]
    named = ", ".join(f"{number} {word}" for number, word in words)
    text = f"{named} kenne ich noch nicht. Ist das ein Name, schreib: nein {n}. Ein normales Wort: ja {n}"

    def sent(shown: tuple[int, ...]) -> None:
        for number, _ in words:
            memory.set_marker(conn, f"asked-{member_id}-{number}", today.isoformat())

    return Part(None, (Line(text),), sends=today.isoweekday() == _SATURDAY, sent=sent)


# ---- the evening of a weekly briefing ----------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Due:
    """A message of its own. `sent` notes it once it is out."""

    text: str
    sent: Callable[[], None]


def due(conn: sqlite3.Connection, member_id: int, now: int) -> Due | None:
    """What this parent gets in the evening: below the weekly briefing that has just gone out the questions, on an
    evening after it the overview."""
    today = datetime.fromtimestamp(now, TZ).date()
    if (briefed := _week_of(conn, member_id, today)) is None:
        return None
    number, asked = settling.sunday_number(conn, member_id, today), settling._asked(conn, member_id)
    if number not in SUNDAYS or _overview_on(conn, member_id) is not None:
        return None
    topic, key = _next(conn, member_id), f"settling-sunday-{member_id}"
    is_missed = memory.marker(conn, key) is None and topic is not None  # nobody has asked yet: it begins today
    if number == 1 or settling.is_first_sunday(conn, member_id, today) or (is_missed and number < SUNDAYS[-1]):
        if topic is None or briefed != today:
            return None
        text = settling._text(conn, member_id, topic, now)
        text = FIRST_TEXT.format(question=text) if not any(one in asked for one in ORDER) else text
        return Due(text, lambda: settling._put(conn, member_id, topic, now))
    if briefed == today:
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
    is_command = missed(typed) is not None or any(form.match(text) for form in (_OVERVIEW, _TURNED, _SETTING))
    is_alone = _is_alone(typed)
    if was.evening in _STEPS and (step := _evening_step(typed, was)) is not None:
        with memory._transaction(conn):
            return _take(conn, member_id, was.evening, step, now)
    open_one = was.evening or was.topic
    if is_alone and open_one in _STEPS and _step(open_one, typed) is None:  # "zu viel" to "zu früh oder zu spät?"
        return Reply(settling._again(conn, member_id, open_one, now))
    if was.topic not in ORDER and not is_command:
        return settling.take(conn, member_id, typed, now, was)
    with memory._transaction(conn):
        said = _command(conn, member_id, typed, text, now)
        if said is None and was.topic in _STEPS and (step := _step(was.topic, typed)) is not None:
            said = _take(conn, member_id, was.topic, step, now)
        if said is None and was.topic == "missing" and _is_nothing(typed):
            said = _take_missing(conn, member_id, typed, now)
    return settling.take(conn, member_id, typed, now, was) if said is None else said


def _is_alone(typed: str) -> bool:
    return _ALONE.fullmatch(" ".join(chat_plans._words(typed))) is not None and "?" not in typed


def _evening_step(typed: str, was: Before) -> int | None:
    """To the question of this evening only the words that it has offered, nothing around them."""
    text = " ".join(chat_plans._words(typed))
    if was.evening not in _STEPS or missed(typed) is not None:
        return None
    if any(form.match(text) for form in (_OVERVIEW, _TURNED, _SETTING)):
        return None
    may_count = _is_alone(typed) or (not was.has_other and _OFFERED.fullmatch(text) is not None)
    return _step(was.evening, typed) if may_count else None


def is_answer(typed: str, was: Before) -> bool:
    """Would `answer` read this as one of a question of a Sunday? Changes nothing."""
    open_one = was.evening or was.topic
    if _evening_step(typed, was) is not None or (_is_alone(typed) and open_one in _STEPS):
        return True
    return was.topic in _STEPS and _step(was.topic, typed) is not None


def is_setting(typed: str) -> bool:
    """`Einspielen`, `Vorschläge: weniger`, `Vorlauf: später`. Decided by the text alone."""
    text = " ".join(chat_plans._words(typed))
    return "?" not in typed and (_OVERVIEW.fullmatch(text) is not None or _setting(text) is not None)


def _command(conn: sqlite3.Connection, member_id: int, typed: str, text: str, now: int) -> Reply | None:
    """`Einspielen`, `Vorschläge: weniger`, `Vorlauf: später`, `Gefehlt: ...`: at any time, whatever is asked."""
    if (said := missed(typed)) is not None:  # first of all, also as a question: it never goes to Claude
        return _take_missing(conn, member_id, said, now)
    if "?" in typed:
        return None
    if (shown := _OVERVIEW.fullmatch(text)) is not None:
        return Reply(overview(conn, member_id, now)) if shown["again"] is None else _begin_again(conn, member_id, now)
    if (found := _setting(text)) is None:
        return None
    topic, step, count = found
    return _take(conn, member_id, topic, step, now) if count is None else _take_amount(conn, member_id, count, now)


def _setting(text: str) -> tuple[Topic, int, int | None] | None:
    """What is set, by which step or to which number."""
    found = _TURNED.fullmatch(text) or _SETTING.fullmatch(text)
    if found is None:
        return None
    topic: Topic = "lead" if found["what"] == "vorlauf" else "amount"
    if topic == "amount" and found["said"] in _COUNTS:
        return topic, 0, _COUNTS[found["said"]]
    word = found["said"]
    if topic == "lead":  # "mehr Vorlauf"
        word = {"mehr": "frueher", "weniger": "spaeter"}.get(word, word)
    return next(((topic, step, None) for step, form in _STEPS[topic].items() if form.fullmatch(word)), None)


def missed(typed: str) -> str | None:
    """What stands behind "Gefehlt:", also mistyped or without a colon. None: the message does not begin like that."""
    first, colon, rest = typed.partition(":")
    words = chat_plans._words(first)
    if colon and len(words) == 1 and words[0].startswith("ge") and settling._looks_like(words[0], ("gefehlt",)):
        return rest
    if (found := _MISSED.fullmatch(typed)) is not None:
        return found["said"]
    return typed if _I_MISSED.fullmatch(typed) else None


def _is_nothing(said: str) -> bool:
    words = {*chat_plans._words(said)}
    return "?" not in said and bool(words & _NOTHING) and words <= _NOTHING | _AROUND_NOTHING


def _step(topic: Topic, typed: str) -> int | None:
    """The answer to the open question. Behind it stands nothing, a reason, or a word that belongs to it: whatever else
    begins like that is another message. "später" alone puts the question off."""
    pieces = [chat_plans.key(piece) or piece for piece in _PIECE.findall(typed)]
    words = [piece for piece in pieces if piece[0].isalnum()]
    if len(words) > MOST_WORDS or "?" in pieces or any(piece.isdecimal() for piece in pieces):
        return None
    if {*words} <= settling._LATER | settling._AROUND_LATER:
        return None
    skipped = _BEFORE | chat_plans._PARTICLES
    # what stands behind a full stop is a message of its own, unless it is the reason
    sentences = [chat_plans._words(one) for one in re.split(r"[.;!\n]", typed)]
    sentences = [*itertools.dropwhile(lambda one: {*one} <= skipped, sentences)]
    if any(one and one[0] not in _REASON and not {*one} <= skipped | _AROUND_STEP for one in sentences[1:]):
        return None
    rest = [*itertools.dropwhile(lambda p: p in skipped or not p[0].isalnum(), pieces)]
    whole = " ".join(p for p in rest if p[0].isalnum() and p not in chat_plans._PARTICLES)
    answer = itertools.takewhile(lambda p: p[0].isalnum() and p not in _REASON, rest)
    text = " ".join(piece for piece in answer if piece not in chat_plans._PARTICLES)
    for step, form in _STEPS[topic].items():
        if step == 0 and form.fullmatch(whole):  # with a reason it may mean the opposite: "passt nicht"
            return step
        if step and (found := form.match(text)) is not None and {*text[found.end() :].split()} <= _AROUND_STEP:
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
    text = AMOUNT_TEXT.format(amount=_NAMED[new], back="mehr" if new < old or new == 1 else "weniger")
    return Reply(end + text, f"Vorschläge: {old}" if new != old else None)


def _note(conn: sqlite3.Connection, member_id: int, topic: Topic, step: int, now: int) -> None:
    settling._settle(conn, member_id, topic, now, answer=_ANSWERS[topic][step])
    memory.end_undo(conn, member_id)
    chat_plans.forget_text(member_id)  # its reason is no order: not for `plane das`


def _take_missing(conn: sqlite3.Connection, member_id: int, said: str, now: int) -> Reply:
    """Whatever comes of it, the message stays here, and so does one that comes right after it."""
    said = " ".join("".join(" " if ord(char) < 32 else char for char in said).split())
    chat_plans.forget_text(member_id)
    settling.guard(conn, member_id, now + confirm.TTL_SECONDS)
    if not any(char.isalnum() for char in said):
        return Reply(MISSING_EMPTY_TEXT)
    if len(said) > MOST_MISSING:
        return Reply(MISSING_LONG_TEXT)
    is_nothing = _is_nothing(said)
    conn.execute("DELETE FROM settling_question WHERE member_id = ? AND topic = 'missing' AND sunday = 2", (member_id,))
    settling._settle(conn, member_id, "missing", now, answer=None if is_nothing else said)
    memory.end_undo(conn, member_id)
    if is_nothing:
        return Reply(NOTHING_MISSING_TEXT)
    return Reply(MISSING_TEXT.format(said=quote(said)))


def _begin_again(conn: sqlite3.Connection, member_id: int, now: int) -> Reply:
    """From today on it is the first day of this parent once more. What moss knows of the family, and whether it may
    count, is not asked again. The beginning is the start of the day: a lost answer takes back a beginning of now."""
    # what was missing is kept until there is a new answer, but the question comes again
    conn.execute(
        "UPDATE OR REPLACE settling_question SET sunday = 2 WHERE member_id = ? AND topic = 'missing' "
        "AND answer IS NOT NULL",
        (member_id,),
    )
    conn.execute(
        "DELETE FROM settling_question WHERE member_id = ? AND sunday < 2 "
        "AND topic NOT IN ('family', 'head', 'counts')",
        (member_id,),
    )
    asked = settling._asked(conn, member_id)
    for topic in ("family", "head", "counts"):
        if topic not in asked or asked[topic].state == "open":
            settling._settle(conn, member_id, topic, now)
    memory.clear_marker(conn, f"settling-sunday-{member_id}")
    conn.execute(
        "UPDATE settling SET begun_at = ?, summed_up_on = NULL WHERE member_id = ?",
        (settling._day_start(now), member_id),
    )
    memory.end_undo(conn, member_id)
    return Reply(AGAIN_TEXT)


def is_only_for_the_writer(typed: str, reply: str, was: Before, *, by_code: bool) -> bool:
    """Is this message or its answer about what was missing, or is it the overview? Then the protocol leaves it out.
    While moss asks what was missing every message may be the answer; later one that no code has understood."""
    if was.topic == "missing" or missed(typed) is not None or NOT_SENT_TEXT in reply:
        return True
    is_clear = by_code and settling.AGAIN_TEXT.format(question="") not in reply
    return (was.stays_here and not is_clear) or _OVERVIEW.fullmatch(" ".join(chat_plans._words(typed))) is not None


def not_understood(conn: sqlite3.Connection, member_id: int, text: str, now: int, was: Before) -> str | None:
    """`settling.not_understood`, but whatever no code knows is the answer to "Was hat dir gefehlt?"."""
    if was.topic is None and not was.stays_here:
        return None
    if brain.by_code(text, datetime.fromtimestamp(now, TZ)) != brain.NoReminder():
        return None
    if was.topic in _STEPS and any(char.isdecimal() for char in text):  # "ja 4, zu viel"
        parts = [part.strip() for part in re.split(r"[,.;\n]|\bund\b", text) if part.strip()]
        if len(parts) > 1 and any(_step(was.topic, part) is not None for part in parts):
            return ONE_BY_ONE_TEXT.format(parts=", ".join(map(quote, parts)))
    if was.topic != "missing":
        said = settling.not_understood(conn, member_id, text, now, was)
        if said is not None or not was.has_missed or not settling._has_a_thing(conn, member_id, text):
            return said
        # it may be the answer of before: moss says that it has kept it here. Written again, it goes its usual way
        with memory._transaction(conn):
            memory.clear_marker(conn, f"settling-missing-{member_id}")
        chat_plans.forget_text(member_id)
        return NOT_SENT_TEXT
    is_wish = re.match(r"(?:mehr|weniger) \w", " ".join(chat_plans._words(text))) is not None  # "Mehr Ideen"
    if not is_wish and not settling._has_a_thing(conn, member_id, text):
        return settling._again(conn, member_id, "missing", now)
    with memory._transaction(conn):
        return _take_missing(conn, member_id, text, now).text


def go_on(conn: sqlite3.Connection, member_id: int, typed: str, now: int, was: Before, *, asks: bool) -> str | None:
    """`settling.go_on`, and on the first Sunday the next of its questions, below the answer to the one before it."""
    today, asked = datetime.fromtimestamp(now, TZ).date(), settling._asked(conn, member_id)
    is_answered = was.evening is not None and was.evening in asked and asked[was.evening].state != "open"
    topic_before = was.evening if is_answered else was.topic
    if topic_before not in ORDER:
        return settling.go_on(conn, member_id, typed, now, was, asks=asks)
    before = asked.get(topic_before)  # None: `Einspielen neu`
    is_evening = before is not None and before.at >= settling._day_start(now)  # on Monday the briefing asks again
    if asks or not is_evening or not settling.is_first_sunday(conn, member_id, today):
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
        elif own is not None and _overview_on(conn, viewer) is not None:  # nothing that the other one does hides it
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


# with one of these words the line is about something else: "Klassentreffen", "Zeugnisse für Bewerbung kopieren"
_NO_AREA: Final = re.compile(r"klassentreffen|bewerbung\w*|winterstreu|regentonnen?|kies|zaehne")


def _area(item: Item, pets: frozenset[str]) -> Topic | None:
    """The fixed rule, by the words of the line and of its plan. In doubt none."""
    if item.checkup:
        return "dates"
    words = {*chat_plans._words(f"{item.text} {item.title or ''}")}
    if any(map(_NO_AREA.fullmatch, words)):
        return None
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
    shared = [*_area_lines(conn, member_id, today), *_rule_lines(conn)]
    morning = scheduler.morning_on(conn, member_id, today + timedelta(days=1))
    amount, lead = agenda.most_new(conn, member_id), _own_lead(conn, member_id)
    full = {1: "einer und dazu, was dringend ist", 3: "bis zu drei", 5: "bis zu fünf"}[amount]
    own = [
        f"Morgenbriefing um {morning:%H:%M} Uhr. Ändern: Briefing um {'8' if morning.hour != 8 else '7'}",
        f"Vorschläge am Sonntag: {full}. Ändern: Vorschläge: {'mehr' if amount == 1 else 'weniger'}",
        f"{_LEAD_IS[lead]}. Ändern: Vorlauf: {'früher' if lead < 0 else 'später'}",
    ]
    if missing := keep.what_was_missing(conn, member_id):
        own.append(f"Gefehlt hat dir: {quote(missing[0])}. Ändern: Gefehlt: …")
    return structure.message(
        "So habe ich euch verstanden",
        [
            "Dahinter steht, wie du es änderst.",
            structure.Part("Für euch beide", shared),
            structure.Part("Nur für dich", own),
        ],
        "Alle Fragen noch einmal: Einspielen neu",
    )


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
        lines.append(f"Wer sich meist kümmert, weiß ich von dir noch nicht: {named}. Schreib: {unsaid[0]}: ich")
    return lines


def _rule_lines(conn: sqlite3.Connection) -> list[str]:
    """Only what both may read, and only what holds."""
    found = [memory.entry(conn, memory.SHARED, number) for number in sorted(memory.rules(conn, memory.SHARED))]
    rules = [one for one in found if one is not None and one.status == "active" and isinstance(one.content, Fact)]
    lines = [f"Regel: {quote(memory.label(one.content))}. Weg damit: Vergiss {one.id}" for one in rules[:MOST_RULES]]
    return lines + (["Alle Regeln: Welche Regeln haben wir?"] if len(rules) > MOST_RULES else [])
