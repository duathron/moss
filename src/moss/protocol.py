"""The voluntary protocol of the pilot: what a parent wrote, whether moss has understood it, and what it answered.

Off until a parent writes `Protokoll an`, and then only for that parent. Every text goes through the filter that stands
in front of Claude (`privacy.outgoing`); a message about health, something private or a present leaves only the note
that one was left out. When in doubt it is left out.

It has a file of its own beside the database: not in the backup, not in the schema, and `late` does not see it. The file
also holds who has switched it on, so without the file it is off. Each parent has numbers of their own: a gap would tell
that the other one uses it too. Entries go after 7 days, reported ones 8 weeks after the report.

Nothing here may cost an answer, and no log line carries a text: `before` and `note` never raise.
"""

import logging
import os
import re
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, get_args

from moss import (
    brain,
    chat_plans,
    confirm,
    family,
    keep,
    leakcheck,
    matching,
    memory,
    pilot,
    privacy,
    receipt,
    store,
    thinking,
)
from moss.cli_text import CLAUDE_NOTICE, HELP_TEXT, NO_TEXT_TEXT, NO_TIME_TEXT
from moss.memory import Plan, Word
from moss.scheduler import TZ
from moss.visible import one_form

if TYPE_CHECKING:
    from moss.late import Knew

log = logging.getLogger(__name__)

KEPT_SECONDS: Final = 7 * 86400
REPORTED_SECONDS: Final = pilot.SECONDS
MAX_TEXT: Final = 1000  # characters of a message in an entry
MAX_REPLY: Final = 300
LISTED: Final = 6  # entries in the answer to `Protokoll`
_SHORT: Final = 110  # characters of each text in it

ON_TEXT: Final = (
    "Dein Protokoll ist an. Ich notiere jede Nachricht von dir mit Uhrzeit, ob ich sie verstanden habe und den Anfang "
    "meiner Antwort, 7 Tage lang. Namen ersetze ich. Gesundheit, Privates und Geschenke für einen von euch lasse ich "
    "aus.\n"
    "Wer den Pi verwaltet, kann es technisch lesen. Umschriebene Gesundheit erkennt der Filter nicht immer.\n"
    "Ansehen: Protokoll. Falsch verstanden: melden. Ausschalten und sofort löschen: Protokoll aus"
)
OFF_TEXT: Final = "Dein Protokoll ist aus. Einträge und Meldungen von dir sind gelöscht."
IS_OFF_TEXT: Final = "Dein Protokoll ist aus. Einschalten: Protokoll an. Dann sage ich dir auch, was ich aufschreibe."
FAILED_TEXT: Final = (
    "Das hat nicht geklappt, an deinem Protokoll ist nichts geändert. Versuch es bitte später noch einmal."
)
UNREADABLE_TEXT: Final = "Dein Protokoll kann ich gerade nicht lesen. Versuch es bitte später noch einmal."
EMPTY_TEXT: Final = "Dein Protokoll ist an, es steht noch nichts darin."
REPORT_OFF_TEXT: Final = (
    "Melden geht nur mit deinem Protokoll, und das ist aus. Einschalten: Protokoll an. Verstehe ich dich danach "
    "falsch, schreib: melden"
)
NO_ENTRY_TEXT: Final = "Eine Nummer {n} gibt es in deinem Protokoll nicht. Alle Nummern zeigt dir: Protokoll"
OMITTED_TEXT: Final = (
    "Nummer {n} habe ich ausgelassen, da steht kein Text. Etwas anderes melden: Schreib Protokoll, dann melden und die "
    "Nummer."
)
ALREADY_TEXT: Final = "Nummer {n} ist schon gemeldet."
QUESTION_TEXT: Final = (
    "Genau das würde ich aufheben, acht Wochen lang, für den, der den Pi verwaltet:\n{entry}\nSoll ich "
    "Nummer {n} melden? Antworte ja oder nein."
)
REPORTED_TEXT: Final = "Nummer {n} ist gemeldet. Wieder löschen: Protokoll aus. Das löscht dein ganzes Protokoll."
NOT_REPORTED_TEXT: Final = "Gut, ich melde nichts."
NOTHING_REPORTED_TEXT: Final = "Nichts gemeldet."
LEFT_OUT: Final = "ausgelassen"

By = Literal["code", "claude", "nobody", "down", "crossed"]
_BY_TEXTS: Final[dict[By, str]] = {
    "code": "verstanden",
    "claude": "verstanden mit Claude",
    "nobody": "nicht verstanden",
    "down": "nicht verstanden, Claude war nicht erreichbar",
    "crossed": "nicht aufgenommen, hat sich mit einer Nachricht von moss überschnitten",
}
_ASKED: Final = "nachgefragt"

_SCHEMA: Final = (
    "CREATE TABLE IF NOT EXISTS taking_part (member_id INTEGER PRIMARY KEY) STRICT",
    "CREATE TABLE IF NOT EXISTS note (member_id INTEGER NOT NULL, number INTEGER NOT NULL, at INTEGER NOT NULL, "
    "by TEXT NOT NULL, asked INTEGER NOT NULL, text TEXT, reply TEXT, reported_at INTEGER, "
    "PRIMARY KEY (member_id, number)) STRICT",
)
_DAMAGED: Final = ("SQLITE_CORRUPT", "SQLITE_NOTADB")


# ---- the file ----------------------------------------------------------------------------------------------------


class _Missing(Exception):  # noqa: N818 - no error: nobody has switched it on
    pass


def path_of(database: Path) -> Path:
    return database.with_name(f"{database.name}.protokoll")


def _path(conn: sqlite3.Connection) -> Path:
    return path_of(Path(next(row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main")))


@contextmanager
def _opened(path: Path, *, create: bool = False) -> Iterator[sqlite3.Connection]:
    """One transaction in the file. Raises `_Missing` without one, and `StoreError` or `sqlite3.Error`."""
    if not create and not os.path.lexists(path):
        raise _Missing
    store._check_dir(path.parent)
    os.close(store._open_file(path, create))
    file = sqlite3.connect(path, autocommit=True, timeout=1.0)
    try:
        for name, value, _ in store.HARDENING:
            file.execute(f"PRAGMA {name}={value}")
        file.execute("PRAGMA temp_store=MEMORY")
        file.execute("BEGIN IMMEDIATE")
        try:
            for table in _SCHEMA:
                file.execute(table)
            before = file.total_changes
            yield file
            file.execute("COMMIT")
        finally:
            if file.in_transaction:
                file.execute("ROLLBACK")
        if file.total_changes > before:
            try:
                file.execute("VACUUM")  # `secure_delete` alone leaves copies, see `store.scrub`
            except sqlite3.Error as exc:
                log.warning("protocol not cleaned, the next change repeats it: %s", type(exc).__name__)
    finally:
        file.close()


def _is_on(file: sqlite3.Connection, member_id: int) -> bool:
    return file.execute("SELECT 1 FROM taking_part WHERE member_id = ?", (member_id,)).fetchone() is not None


def _forget_old(file: sqlite3.Connection, now: int) -> None:
    """Also what lies in the future: the clock was wrong, and it would stay too long."""
    file.execute(
        "DELETE FROM note WHERE reported_at IS NULL AND at NOT BETWEEN :now - :kept AND :now "
        "OR reported_at NOT BETWEEN :now - :reported AND :now",
        {"now": now, "kept": KEPT_SECONDS, "reported": REPORTED_SECONDS},
    )


def forget_old(conn: sqlite3.Connection, now: int) -> None:
    """In every round of moss, also when nobody writes. A damaged file is emptied: nobody can read it, and nothing in it
    would ever be deleted."""
    path = _path(conn)
    try:
        with _opened(path) as file:
            _forget_old(file, now)
    except _Missing:
        return
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorname", "") not in _DAMAGED:
            raise
        os.truncate(path, 0)
        log.warning("protocol damaged, emptied")


# ---- what must not stand in it -----------------------------------------------------------------------------------

# Words with which moss or a parent says that something is for one person only.
_FOR_ONE: Final = re.compile(
    r"\b(?:privat|geheim|heimlich|ueberrasch|verrat)\w*|\bnur (?:fuer (?:mich|dich)|du|ich|dir|mir)\b"
)
_HEAD: Final = re.compile(r"kopf\b")
_THOUGHTS: Final = re.compile(r"\bgedanken?\b")
_COUNTS: Final = re.compile(
    r"\b\d+ (?:\w+ ){0,2}(?:schritte?|vorhaben|erinnerungen?|eintraege?|dinge?|sachen?|termine?|vorschlaege?)\b"
    r"|\bweitere\b"
)
_NO_TOPIC: Final = frozenset(
    map(
        chat_plans._stem,
        chat_plans._set(
            """uhr termin tag woche monat jahr januar februar maerz april mai juni juli august september oktober
            november dezember"""
        ),
    )
)
_LIST_LINES: Final = 3  # so many line breaks: a list, and what is private can be one of its lines
_BESIDE: Final = timedelta(days=400)  # so far a parent asks for appointments

# Fixed sentences of moss whose example the filter takes for a doctor or a present.
_FIXED: Final = (
    (CLAUDE_NOTICE, ""),
    (HELP_TEXT, "(die Hilfe)"),
    *((text, text.replace("an den Zahnarzt.", "an …")) for text in (NO_TIME_TEXT, NO_TEXT_TEXT)),
)


@dataclass(frozen=True, repr=False)
class Private:
    """What only this parent may read. `gathered`: thoughts moss has offered to keep and that wait for a yes. `people`:
    the words in the names of the family. They are replaced, so a name in common tells nothing."""

    kept: frozenset[str]
    gathered: frozenset[str]
    hidden: frozenset[str]  # words that only the other parent has called a name: a placeholder would tell
    people: frozenset[str]


def _private(conn: sqlite3.Connection, member_id: int, today: date) -> Private:
    kept: set[str] = set()
    alone: set[int] = set()
    words: list[Word] = []
    said = keep.answers(conn, member_id)
    for kind in get_args(memory.Kind):
        for status in get_args(memory.Status):
            for entry in memory.entries(conn, member_id, kind, status):
                content = entry.content
                if isinstance(content, Word):
                    words.append(content)
                elif entry.private or entry.health:
                    alone.add(entry.id)
                    kept.add(memory.label(content))
                    if isinstance(content, Plan):
                        kept |= {content.occasion, content.note or "", *content.questions}
                        kept |= {step.text for step in content.steps}
                        kept |= {text for one in said.get(entry.id, ()) for text in (one.question or "", one.text)}
    kept |= {word.word for word in words if word.source_entry in alone}
    kept |= {one.text for one in keep.thoughts(conn, member_id) if one.is_own and not one.is_shared}
    days = (today - _BESIDE).isoformat(), (today + _BESIDE).isoformat()
    alone_in = {*store.appointments(conn, member_id, *days)} - {*store.shared_appointments(conn, *days)}
    kept |= {title for *_, title in alone_in}
    called = {leakcheck.fold(word) for word in memory.called_names(conn)}
    return Private(
        frozenset(kept) - {"", store.NO_TITLE},
        frozenset(confirm.thoughts_asked_about(conn, member_id)),
        frozenset(called - {leakcheck.fold(word.word) for word in words}),
        frozenset(
            word
            for name in memory.names(conn)
            for one in (name.name, *name.nicknames)
            for key in chat_plans._words(one)
            for word in (key, f"{key}s")
        ),
    )


def _tells(text: str, private: Iterable[str], people: frozenset[str]) -> bool:
    """Does this text name one of these things? One word in common is enough: when in doubt it is left out."""

    def words_of(one: str) -> str:
        return " ".join(word for word in chat_plans._words(one) if word not in people)

    def stems(words: str) -> list[str]:
        found = chat_plans._stems(words)
        return [stem for stem in found if len(stem) > 2 and stem not in chat_plans._COMMON and stem not in _NO_TOPIC]

    whole = words_of(text)
    said = stems(whole)
    for words in map(words_of, private):
        if words and re.search(rf"\b{re.escape(words)}\b", whole):
            return True
        if any(chat_plans._alike(a, b) for a in stems(words) for b in said):
            return True
    return False


# What the messages of the last day were about that were left out for their own words. Only in memory: the next one is
# often the same thing again without the word "Geschenk" or "privat", and nothing stored tells what it is about.
_left_out: dict[int, list[tuple[int, str]]] = {}


_ORDERS: Final = chat_plans._set("merk merke plane zeig zeige schreib schreibe weisst erinnere kopf leeren")


def _things(text: str) -> str:
    return " ".join(word for word in matching.read(text).things if chat_plans.key(word) not in _ORDERS)


def _recent(member_id: int, now: int) -> list[str]:
    kept = [(at, text) for at, text in _left_out.get(member_id, []) if 0 <= now - at <= 86400]
    _left_out[member_id] = kept
    return [text for _, text in kept]


@dataclass(frozen=True, repr=False)
class Heard:
    """One message and what moss made of it. `by` None: it had crossed a text of moss and was not taken up. `is_unread`:
    nobody has understood it, and the only thought in the answer is the offer to keep it as one."""

    text: str = field(repr=False)
    reply: str = field(repr=False)
    by: Literal["code", "claude", "nobody", "down"] | None
    asked: bool
    is_unread: bool
    empties_head: bool


def _filtered(
    conn: sqlite3.Connection, member_id: int, now: int, heard: Heard, was: Private, after: Private
) -> tuple[str, str] | None:
    """The message and the answer as they may stand in the file. None: it is left out."""
    reply = heard.reply
    for fixed, instead in _FIXED:
        reply = reply.replace(fixed, instead)
    texts = (heard.text, reply)
    if heard.empties_head or was.kept != after.kept or len(heard.text) > brain.MAX_INPUT_CHARS:
        return None
    both = "\n".join(texts)
    folded = [" ".join(chat_plans._words(text)) for text in texts]
    names, plain_words = family.for_filter(conn, member_id)
    is_for_one = [
        _FOR_ONE.search(words) or thinking.gift_for([text], names) is not None
        for words, text in zip(folded, texts, strict=True)
    ]
    if is_for_one[0] or _HEAD.match(folded[0]) or privacy.is_health(heard.text, names):
        _left_out.setdefault(member_id, []).append((now, _things(heard.text)))
        return None
    if is_for_one[1]:
        return None
    people = after.people
    if _tells(both, _recent(member_id, now), people):
        return None
    if not heard.is_unread and _THOUGHTS.search(folded[1]):
        return None
    if _tells(both, was.kept, people) or any(word in leakcheck.fold(both) for word in after.hidden):
        return None
    if not heard.is_unread and _tells(both, after.gathered, people):
        return None
    if was.kept and (reply.count("\n") >= _LIST_LINES or _COUNTS.search(folded[1])):
        return None
    sent = privacy.outgoing(
        "verstehen",
        [privacy.Piece(text=text, private=False, health=False, creator=0) for text in texts],
        names=names,
        plain_words=plain_words,
        asked_by=None,
        today=datetime.fromtimestamp(now, TZ).date(),
        birthday=None,
    )
    if isinstance(sent, privacy.NotSent):
        return None
    message, answer = sent.texts
    return _cut(message, MAX_TEXT), _cut(answer, MAX_REPLY)


def _cut(text: str, size: int) -> str:
    return text if len(text) <= size else f"{text[: size - 1]}…"


# ---- one message -------------------------------------------------------------------------------------------------


def before(conn: sqlite3.Connection, member_id: int, now: int) -> Private | None:
    """How it was before moss took up a message. None: this parent has no protocol, or it cannot be written."""
    try:
        with _opened(_path(conn)) as file:
            if not _is_on(file, member_id):
                return None
        return _private(conn, member_id, datetime.fromtimestamp(now, TZ).date())
    except _Missing:
        return None
    except Exception as exc:
        log.warning("protocol not written: %s", type(exc).__name__)
        return None


def note(conn: sqlite3.Connection, member_id: int, now: int, was: Private | None, heard: Heard) -> None:
    """Writes the entry of this message. The answer stands already: whatever goes wrong here, nobody notices."""
    if was is None:
        return
    try:
        after = _private(conn, member_id, datetime.fromtimestamp(now, TZ).date())
        try:
            texts = _filtered(conn, member_id, now, heard, was, after)
        except ValueError:  # the names of the family cannot be read
            texts = None
        message, reply = texts or (None, None)
        by = "" if texts is None else heard.by or "crossed"
        with _opened(_path(conn)) as file:
            if new := after.kept - was.kept:
                _take_out(file, member_id, new, after.people)
            file.execute(
                "INSERT INTO note (member_id, number, at, by, asked, text, reply) "
                "SELECT ?1, (SELECT ifnull(max(number), 0) + 1 FROM note WHERE member_id = ?1), ?2, ?3, ?4, ?5, ?6 "
                "WHERE EXISTS (SELECT 1 FROM taking_part WHERE member_id = ?1)",
                (member_id, now - now % 60, by, texts is not None and heard.asked, message, reply),
            )
    except _Missing:
        return
    except Exception as exc:
        log.warning("protocol not written: %s", type(exc).__name__)


def _take_out(file: sqlite3.Connection, member_id: int, new: frozenset[str], people: frozenset[str]) -> None:
    """Something private is new, perhaps out of a message that nobody had understood: the entries that tell of it go.
    Not a reported one: the parent has read exactly that text and has said yes."""
    for entry in _entries(file, member_id):
        if entry.reported_at is None and _tells(f"{entry.text or ''}\n{entry.reply or ''}", new, people):
            file.execute(
                "UPDATE note SET by = '', asked = 0, text = NULL, reply = NULL WHERE member_id = ? AND number = ?",
                (member_id, entry.number),
            )


# ---- the commands ------------------------------------------------------------------------------------------------

_SHOW: Final = re.compile(r"(?:(?:zeig|zeige)(?: mir)? )?(?:(?:das|mein) )?protokoll(?: (?:an)?zeigen)?")
_SWITCH: Final = re.compile(
    r"(?:(?:schalte )?(?:(?:das|mein) )?)protokoll (?:(an|ein|einschalten|anschalten|anmachen|starten)"
    r"|(?:aus|ausschalten|abschalten|ausmachen|beenden|loeschen))"
)
_REPORT: Final = re.compile(r"(?:das )?meld(?:en|e)(?: (?:das|(?:nummer |nr )?(\d{1,6})))?")


@dataclass(frozen=True)
class Reply:
    """`said`: what the answer was, for `receipt.last_text`."""

    text: str = field(repr=False)
    said: receipt.LastText


@dataclass(frozen=True, repr=False)
class _Entry:
    number: int
    at: int
    by: str
    asked: bool
    text: str | None
    reply: str | None
    reported_at: int | None

    @property
    def is_left_out(self) -> bool:
        return self.text is None

    def lines(self, size: int | None = None, *, is_numbered: bool = True) -> str:
        at = datetime.fromtimestamp(self.at, TZ)
        what = [LEFT_OUT] if self.is_left_out else [_BY_TEXTS[self.by]]  # type: ignore[index]
        what += [_ASKED] * self.asked + ["gemeldet"] * (is_numbered and self.reported_at is not None)
        head = f"{chat_plans._WEEKDAYS[at.weekday()]}, {at:%d.%m. %H:%M}: {', '.join(what)}"
        if is_numbered:
            head = f"Nummer {self.number}, {head}"
        if self.is_left_out:
            return head
        texts = (self.text or "", self.reply or "")
        if size is not None:
            texts = tuple(_cut(" ".join(text.split()), size) for text in texts)  # type: ignore[assignment]
        return f"{head}\nNachricht: „{texts[0]}“\nAntwort: „{texts[1]}“"


_COLUMNS: Final = "number, at, by, asked, text, reply, reported_at"


def _entries(file: sqlite3.Connection, member_id: int) -> list[_Entry]:
    rows = file.execute(f"SELECT {_COLUMNS} FROM note WHERE member_id = ? ORDER BY number DESC", (member_id,))  # noqa: S608
    return [_Entry(*row) for row in rows]


def claim(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> Reply | None:
    """`Protokoll`, `Protokoll an`, `Protokoll aus`, `melden` and `melden 3`. None: it is something else."""
    said = " ".join(w for w in chat_plans._words(one_form(typed)) if w not in chat_plans._PARTICLES)
    switch, report = _SWITCH.fullmatch(said), _REPORT.fullmatch(said)
    info = receipt.LastText("info", now)
    if switch is not None and "?" not in typed:
        return _switched(conn, member_id, bool(switch[1]), now)
    if switch is None and report is None and _SHOW.fullmatch(said) is None:
        return None
    try:
        entries = _own(conn, member_id, now)
    except (sqlite3.Error, store.StoreError) as exc:
        log.warning("protocol not read: %s", type(exc).__name__)
        return Reply(UNREADABLE_TEXT, info)
    if entries is None:
        return Reply(IS_OFF_TEXT if report is None else REPORT_OFF_TEXT, info)
    if not entries:
        return Reply(EMPTY_TEXT, info)
    if report is None:
        return Reply(_listed(entries), info)
    number = entries[0].number if report[1] is None else int(report[1])
    entry = next((one for one in entries if one.number == number), None)
    if entry is None:
        return Reply(NO_ENTRY_TEXT.format(n=number), info)
    if entry.reported_at is not None:
        return Reply(ALREADY_TEXT.format(n=number), info)
    if entry.is_left_out:
        return Reply(OMITTED_TEXT.format(n=number), info)
    asked = receipt.LastText("info", now, number=number, about="report")
    return Reply(QUESTION_TEXT.format(entry=entry.lines(), n=number), asked)


def _own(conn: sqlite3.Connection, member_id: int, now: int) -> list[_Entry] | None:
    """The latest first. None: it is off."""
    try:
        with _opened(_path(conn)) as file:
            if not _is_on(file, member_id):
                return None
            _forget_old(file, now)
            return _entries(file, member_id)
    except _Missing:
        return None


def _listed(entries: list[_Entry]) -> str:
    last = entries[:LISTED]
    head = "Dein Protokoll" if len(last) == len(entries) else f"Dein Protokoll, die letzten {len(last)}"
    end = "Falsch verstanden? Schreib: melden und die Nummer"
    return "\n".join([f"{head}. Namen sind ersetzt.", *(one.lines(_SHORT) for one in reversed(last)), end])


def _switched(conn: sqlite3.Connection, member_id: int, on: bool, now: int) -> Reply:
    try:
        with _opened(_path(conn), create=on) as file:
            if on:
                file.execute("INSERT OR IGNORE INTO taking_part VALUES (?)", (member_id,))
            else:
                for table in ("taking_part", "note"):
                    file.execute(f"DELETE FROM {table} WHERE member_id = ?", (member_id,))  # noqa: S608
                _left_out.pop(member_id, None)
    except _Missing:
        pass
    except (sqlite3.Error, store.StoreError) as exc:
        log.warning("protocol not switched: %s", type(exc).__name__)
        return Reply(FAILED_TEXT, receipt.LastText("info", now))
    back = receipt.LastText("info", now, about="setting", thing="Protokoll aus" if on else "Protokoll an")
    return Reply(ON_TEXT if on else OFF_TEXT, back)


def answer(conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None) -> Reply | None:
    """The yes or no to "Soll ich Nummer 3 melden?". Only if that is the last thing moss has written that its writer
    could know: so it means nothing else, and a yes to anything else reports nothing."""
    said = confirm.read_answer(typed)
    if said is None:
        return None
    last = receipt.last_text(conn, member_id, now, knew)
    if last is None or last.about != "report" or not 0 <= now - last.at <= confirm.TTL_SECONDS:
        return None
    info = receipt.LastText("info", now)
    if not said.yes:
        return Reply(NOT_REPORTED_TEXT, info)
    try:
        with _opened(_path(conn)) as file:
            changed = file.execute(
                "UPDATE note SET reported_at = ? WHERE member_id = ? AND number = ? AND text IS NOT NULL",
                (now, member_id, last.number),
            ).rowcount
    except (_Missing, sqlite3.Error, store.StoreError) as exc:
        log.warning("protocol not written: %s", type(exc).__name__)
        return Reply(FAILED_TEXT, info)
    return Reply((REPORTED_TEXT if changed else NO_ENTRY_TEXT).format(n=last.number), info)


# ---- on the device -----------------------------------------------------------------------------------------------


def reported_text(database: Path, now: datetime | None = None) -> str:
    """Only what was reported, the oldest message first, and not by whom: no number either, for each parent has their
    own."""
    at = int((now or datetime.now(UTC)).timestamp())
    try:
        with _opened(path_of(database)) as file:
            rows = file.execute(
                f"SELECT {_COLUMNS} FROM note WHERE text IS NOT NULL AND reported_at BETWEEN ? AND ? "  # noqa: S608
                "ORDER BY at, reported_at",
                (at - REPORTED_SECONDS, at),
            ).fetchall()
    except _Missing:
        rows = []
    except sqlite3.Error:
        raise store.StoreError("protocol unreadable") from None
    return "\n\n".join(_Entry(*row).lines(is_numbered=False) for row in rows) or NOTHING_REPORTED_TEXT
