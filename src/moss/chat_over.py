"""No sentence is lost, and what is over is asked about once (part W8-4).

- What nobody understood can become a thought of its writer. It stays in the house: nothing here goes to Claude, and the
  other parent never learns of it. In doubt moss does not ask: a question below a "danke" is worse than none.
- A need ("mika braucht neue hausschuhe") becomes a small proposal, or with a time of day a reminder, in the parent's
  own words. Only a sentence that says so does that, and the other parent sees it after the yes at the earliest.
- What moss says by itself here never asks for a yes or no: an old "ja" must not reach it.
"""

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final

from moss import (
    brain,
    chat_back,
    chat_dates,
    chat_facts,
    chat_match,
    chat_plans,
    confirm,
    keep,
    matching,
    memory,
    parse,
    scheduler,
    state,
    store,
    thinking,
    words,
)
from moss.briefing import Line, Part
from moss.chat_plans import day_words, key
from moss.cli_text import WELCOME_TEXT, quote
from moss.memory import Fact, Gathered, Plan, Step
from moss.parse import Proposal
from moss.scheduler import TZ

MOST_CHARS: Final = 200  # of a thought
LATEST: Final = store.SAID_DAYS  # what is over for longer nobody is asked about, however long moss was off

KEEP_TEXT: Final = (
    "Soll ich es mir als Gedanken merken? Sonntags sage ich dir, wie viele warten. Antworte ja oder nein."
)
OCCASION_TEXT: Final = "Mit Tag denke ich es durch. Schreib: plane {what} am …"
OCCASION_ALONE_TEXT: Final = "Mit Tag mache ich ein Vorhaben daraus. Schreib: plane {what} am …"  # without Claude
LAPSED_TEXT: Final = "{what} ({when}) habe ich nicht gespeichert, dein Ja fehlte. {then}"
AGAIN_TEXT: Final = "Soll ich doch, schreib es mir noch einmal."
TOO_LATE_TEXT: Final = "Der Zeitpunkt ist inzwischen vorbei."
PART_IS_NEW_TEXT: Final = "{part} finde ich bei dir noch nicht."
TWO_TIMES_TEXT: Final = "Darin stehen zwei Zeiten, gespeichert habe ich nichts."
OVER_TEXT: Final = (
    "{was} Offen ist noch: {steps}. Ist alles erledigt, schreib: {done}. Nicht mehr nötig: streiche {number}"
)
GREETING_TEXT: Final = (
    f"{WELCOME_TEXT}Ab jetzt bekommst du morgens von mir, was ansteht, und am Sonntagabend einen Blick auf die Woche. "
    "Schreib mir einfach, woran ich denken soll. Neues gilt erst nach deinem Ja. Mehr zeigt: Hilfe"
)


def _set(text: str) -> frozenset[str]:
    return frozenset(map(key, text.split()))


def _day(at: int) -> date:
    return datetime.fromtimestamp(at, TZ).date()


# ---- a sentence that nobody understood ---------------------------------------------------------------------------

# Nouns of small talk. Alone they are nothing to remember.
_SMALL_TALK: Final = _set(
    """frage fragen
    ahnung wetter lust mal stress quatsch mist unsinn problem probleme idee ideen spaß glück zeit weg gruß grüße
    dank gott ruhe tag tage abend nacht morgen mittag wochenende gute guten gut gutes super laut schatz mensch leute
    witz ernst fall sinn art stimmung laune feierabend pech himmel hilfe test moment sekunde minute stunde liebe lieb
    recht schuld scherz blödsinn kram zeug hause pause wahnsinn hammer klasse spitze beste besten bester"""
)
_HELPERS: Final = _set("haben sein werden können müssen sollen wollen dürfen mögen sagen meinen wissen vergessen")
# With one of them at its end a sentence has only begun.
_GOES_ON: Final = _set(
    """der die das den dem des ein eine einen einem einer mein meine meinen meinem meiner unser unsere unseren und oder
    aber weil dass wenn ob für mit von vom zu zum zur bei beim in im am an auf aus nach ohne wegen vor gegen über"""
)
_CLAUSE: Final = _set("weil dass wenn falls ob obwohl damit sobald")
_VERB_FIRST: Final = re.compile(  # a question without its mark, in the form of `key`
    r"(?:und )?(?:(?:ist|sind|hat|gibt|kann|kommt|geht|darf|weiss|braucht|habt|war|waren)\b"
    r"|(?:haben|koennen|muessen|muss|soll|sollen|wollen|will|brauchen|sollten|koennten|duerfen|gehen|fahren)"
    r" (?:ich|wir|er|sie|es|man|die|der|das|euch)\b)"
)
_IS_DONE: Final = _set("ist sind hab habe haben")
# "das Essen war lecker", "danke für das Bild": said to be said. It is over by Sunday.
_PASSING: Final = _set("war waren hatte hatten gab gabs danke gerade gleich jetzt geheiratet umgezogen verspätung stau")
# "wir essen heute Pizza": of today or of a day that is over, and nothing is left to do.
_TODAY: Final = _set("heute gestern vorgestern vorhin eben soeben")
_DAYS_AND_MONTHS: Final = "|".join(map(key, (*parse._WEEKDAYS, *parse._MONTH_NUMBER)))
_AHEAD: Final = re.compile(
    r"(?<!\bheute )(?<!\bgestern )\bmorgen\b"
    r"|\b(?:uebermorgen|bald|spaeter|bis|naechste\w*|kommende\w*|wochenende|[0-9]+ [0-9]+"
    rf"|in \w+ (?:tage?n?|wochen?|monate?n?|jahre?n?)|{_DAYS_AND_MONTHS})\b"
)
_NEWS_FIRST: Final = _set("bin komme stehe sitze fahre so")  # "stehe im Stau", "so viel Arbeit"
_GOES: Final = _set("geht gehe gehen fährt fahre fahren kommt kommen")
_NOT_DONE: Final = _set("muss müssen soll sollen sollte sollten noch nicht will wollen")
_NEEDS: Final = _set("muss müssen müssten sollte sollten brauche brauchen braucht")
_LEFT_OPEN: Final = _NOT_DONE | _NEEDS | _set("vergessen verloren kaputt fehlt fehlen leer alle")
_TENS: Final = "zwanzig|dreissig|vierzig|fuenfzig|sechzig|siebzig|achtzig|neunzig|hundert"
_AGE: Final = rf"(?:[0-9]{{1,3}}|\w*(?:{_TENS}))"
_OCCASIONS: Final = tuple(
    (re.compile(form), what)
    for form, what in (
        (r"\bheirate(?:t|n)\b|\bhochzeit\b", "Hochzeit"),
        (r"\btaufe\b|\bgetauft\b", "Taufe"),
        (r"\bumzug\b|\b(?:umziehen|umzieht)\b|\b(?:ziehen|zieht|ziehe)\b.*\bum\b", "Umzug"),
        (r"\beinschulung\b|\beingeschult\b", "Einschulung"),
        (r"\bkommunion\b", "Kommunion"),
        (r"\bkonfirmation\b", "Konfirmation"),
        (rf"\bgeburtstag\b|\bwird (?:(?:im|am|bald) (?:\w+ )?)?{_AGE}(?=$| (?:jahre?|im|am|und)\b)", "Geburtstag"),
    )
)


def _is_question(typed: Sequence[str], text: str) -> bool:
    plain = " ".join(typed)
    return "?" in text or any(form.match(plain) for form in (chat_plans._ASKS, _VERB_FIRST))


def _is_half(typed: Sequence[str], text: str) -> bool:
    is_open = typed[-1] in _GOES_ON or text.endswith((",", ":", "-", "…", "..."))
    return is_open or (typed[0] in _CLAUSE and "," not in text)


def _is_to_do(written: Sequence[str]) -> bool:
    """ "heute Zahnarzt anrufen", but not "Mika geht heute schwimmen": the only verb stands at the end."""
    verbs = [w for w in written if w.islower() and (words.is_verb(w) or key(w) in _GOES)]
    return verbs == [written[-1]] and written[-1].endswith("n")


def _is_report(said: matching.Said, written: Sequence[str]) -> bool:
    """Only told, and nothing to come back to: "Die Schuhe sind gekauft". An invitation is not."""
    typed = [key(w) for w in written]
    if _NOT_DONE & {*typed}:
        return False
    is_done = any(one.kind in ("participle", "state") and "invite" not in one.groups for one in said.doings)
    if typed[0] in _NEWS_FIRST or _PASSING & {*typed}:
        return True
    if _TODAY & {*typed} and not _LEFT_OPEN & {*typed} and _AHEAD.search(" ".join(typed)) is None:
        return not _is_to_do(written)
    return said.done or (is_done and bool(_IS_DONE & {*typed}))


def _is_noun(word: str) -> bool:
    """Only a noun, or a long word that ends with one ("Laternenbasteln")."""
    known, noun = words.load().known, word[:1].upper() + word[1:].lower()
    if noun in known:
        return not words.is_small_word(word)
    if len(word) < 7 or words.is_small_word(word) or words.is_listed(word):
        return False
    return any(word[n:].capitalize() in known for n in range(3, len(word) - 3))


def _has_a_thing(text: str, said: matching.Said) -> bool:
    """Is there something in it that a parent could mean on Sunday?"""
    written = chat_plans._WORD.findall(text)
    typed = [key(w) for w in written]
    things = [w for w in said.things if len(w) > 2 and key(w) not in _SMALL_TALK]
    verbs = {d.typed for d in said.doings if d.kind == "infinitive"}
    verbs |= {w for w in written if w.islower() and key(w) not in _HELPERS | _SMALL_TALK and words.is_verb(w)}
    if written[-1] in verbs and written[-1].endswith("n") and (said.people or any(w not in verbs for w in things)):
        return True  # "Reifen wechseln", "Oma anrufen"
    for word in things:
        if _is_noun(word):
            return True
        n = written.index(word) if word in written else 0
        if word[0].isupper() and (words.is_known(word, True) or not words.is_listed(word)):
            behind = typed[n + 1] if n + 1 < len(typed) else ""
            # else the capital is only the one of the sentence
            if n > 0 or behind in matching._PREPOSITIONS or _NEEDS & {*typed}:
                return True
    return False


def _people(conn: sqlite3.Connection, member_id: int) -> list[tuple[str, ...]]:
    """Whom this parent knows here. A name alone is nothing to remember. A name that only the other parent has stored
    changes nothing."""
    facts = [one.content for one in memory.entries(conn, member_id, "fact", "active")]
    return [(f.name, *f.nicknames) for f in facts if isinstance(f, Fact) and f.kind in ("person", "animal")]


def _is_worth_it(text: str, occasion: str | None, people: Sequence[tuple[str, ...]]) -> bool:
    typed = chat_plans._words(text)
    if not typed or typed[0] in chat_plans._SAY_YES | chat_plans._SAY_NO or _is_question(typed, text):
        return False
    if typed[0].isdigit():  # "37 wartet noch": of a thing with a number, and nearly a command
        return False
    said = matching.read(text, people)
    if _is_half(typed, text) or _is_report(said, chat_plans._WORD.findall(text)):
        return False
    return occasion is not None or _has_a_thing(text, said)


def _is_asked(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """Does something else wait for an answer of this parent?"""
    visits = chat_plans.visits_asked(member_id)
    return bool(
        confirm.asked_at(conn, member_id, now)
        or chat_facts.asked_at(conn, member_id, now)
        or chat_plans.in_talk(member_id, now)
        or chat_plans.takes_ok(member_id, now, lambda at: True)
        or (visits is not None and _day(visits.at) == _day(now))
    )


def offer(conn: sqlite3.Connection, member_id: int, text: str, now: int, reason: str) -> str | None:
    """Below the answer to a message that nobody understood. `reason`: as in `chat.WHY_TEXTS`. It may store a
    question."""
    is_letter = chat_plans._is_long(text)  # `plane das` is for those
    text = " ".join(chat_plans._one_form(text).split())
    if is_letter or not text or len(text) > MOST_CHARS or _is_asked(conn, member_id, now):
        return None
    plain = " ".join(chat_plans._words(text))
    occasion = next((what for form, what in _OCCASIONS if form.search(plain)), None)
    if not _is_worth_it(text, occasion, _people(conn, member_id)):
        return None
    try:
        thought = memory._text(text, MOST_CHARS)  # as it is stored
    except memory.EntryError:  # a sign that cannot be stored
        return None
    if any(one.text.casefold() == thought.casefold() for one in keep.thoughts(conn, member_id)):
        return None
    if not confirm.gather(conn, member_id, Gathered("thoughts", (thought,)), now):
        return None
    if occasion is None:
        return KEEP_TEXT
    hint = OCCASION_TEXT if reason in ("asked", "refusal", "schema", "length") else OCCASION_ALONE_TEXT
    return f"{hint.format(what=occasion)}\n{KEEP_TEXT}"


# ---- a need, and the new part of a message ------------------------------------------------------------------------

_NEEDS_IT: Final = _set("brauche brauch brauchen braucht bräuchte bräuchten")
# With one of these it is no need, or nobody can plan it yet: "irgendwas mit Turnschuhen, glaub ich".
_NO_NEED: Final = _set(
    "nicht nichts kein keine keinen keinem keiner nie wenn falls ob irgendwas irgendetwas glaub glaube vielleicht evtl"
)
# "ich brauche Urlaub": nothing to plan for the family.
_FOR_MYSELF: Final = _SMALL_TALK | _set(
    "urlaub kaffee schlaf bett wein bier nerven geduld kraft energie luft arbeit kind kinder eltern familie frau mann"
)
_REST: Final = ("schlaf", "pause", "ruhe", "zeit", "hilfe", "liebe", "naehe", "aufmerksamkeit")  # "Mittagsschlaf"
# Things a family has and uses up, wears out or outgrows. A longer word that ends with one is a kind of it.
_WARES: Final = tuple(
    _set(
        """milch eier brot brötchen butter käse wurst obst gemüse bananen äpfel kartoffeln nudeln reis mehl zucker salz
        öl kaffee tee müsli joghurt brei wasser saft futter streu windel windeln tücher creme seife shampoo zahnpasta
        zahnbürste zahnbürsten mittel tabs pulver papier tüten beutel säcke folie socken strümpfe strumpfhose
        strumpfhosen hose hosen hemd hemden shirt shirts pulli pullis pullover jacke jacken mantel kleid kleider body
        bodys schlafanzug schlafanzüge schuh schuhe stiefel sandalen mütze mützen handschuhe schal helm rucksack ranzen
        fahrrad laufrad roller kindersitz matratze heft hefte stift stifte buch bücher kleber batterie batterien karte
        karten umschläge briefmarken geschenk flasche flaschen dose dosen kerzen glühbirne glühbirnen"""
    )
)
_GETTING: Final = _set(
    """kaufen einkaufen nachkaufen besorgen bestellen nachbestellen holen abholen mitbringen beschaffen auftreiben
    leihen ausleihen mieten"""
)
_MUST: Final = "(?:muss|muessen|soll|sollen|sollte|sollten|muesste|muessten)"
_ADVERBS: Final = r"(?:(?:schon|fast|jetzt|bald|leider|auch|wieder|langsam|komplett|viel|total|ganz|eh|nun) )*"
# "das paket braucht drei tage": how long something takes. "in zwei wochen" says when.
_HOW_LONG: Final = re.compile(
    r"(?<!\bin )(?<!\balle )(?<!\bvor )(?<!\bfuer )\b(?:[0-9]+|einen?|eine|zwei|drei|vier|fuenf|sechs|sieben|acht|neun"
    r"|zehn|zwanzig|dreissig|\w+zig|\w+zehn|halbe|paar|anderthalb|mehrere) (?:(?:gute|halbe|knappe|ganze|volle) )?"
    r"(?:sekunden?|min|minuten?|minuetchen|stuendchen|stunden?|std|tage?n?|wochen?|monate?n?|jahre?n?)\b"
    r"|\b(?:laenger|lange|zeit|ewig|ewigkeit)\b"
)
# "ich brauche das auto am freitag": who uses it, and nothing to get.
_USES: Final = re.compile(
    r"\b(?:ich|wir) brauch\w* (?:\w+ ){0,2}(?:das|den|die|dein\w*) (?:auto|wagen|schluessel|handy|laptop|nummer)\b"
)
_NO_MORE: Final = re.compile(
    r"(?:.* )?(?:hat|haben|habe|hab|gibts?|ist|sind) (?:.* )?keine?n? (?:.+) mehr(?: (?:da|hier|daheim|uebrig))?"
)
_RUN_OUT: Final = re.compile(
    rf".* (?:ist|sind) {_ADVERBS}(?:alle|leer|aufgebraucht|zu (?:klein|kurz|eng)(?: geworden)?)"
    r"|.* pass(?:t|en) (?:\w+ ){0,3}nicht mehr|(?:.* )?fehl(?:t|en)(?: .*)?"
)
_BROKEN: Final = re.compile(rf".* (?:ist|sind|geht|gehen) {_ADVERBS}kaputt(?: gegangen)?")
_SENTENCES: Final = re.compile(r"(?<=[^\W\d][.!?;])\s+|\s*\n\s*|;\s*")
_MOST_WORDS_OF_A_TIME: Final = 6


@dataclass(frozen=True, repr=False)
class Taken:
    """What becomes of something new. `said`: the answer, or with `proposal` what stands below the question about that
    reminder. `is_kept`: it is the offer to keep it as a thought, of the whole message or (`is_whole_answer`) of the
    part it names."""

    said: str
    proposal: Proposal | None = None
    is_kept: bool = False
    is_whole_answer: bool = False


def _sentences(text: str) -> list[str]:
    return [one.strip() for one in _SENTENCES.split(text) if one.strip()]


def _is_ware(word: str) -> bool:
    typed = key(word)
    return any(typed.endswith(ware) and len(typed) - len(ware) not in (1, 2) for ware in _WARES)


def is_used_up(name: str) -> bool:
    """Is it something that families use up, with a word that moss knows for it?"""
    return _is_ware(name.split()[-1])


def _is_gone(text: str, plain: str, things: Sequence[str]) -> bool:
    """ "ben hat keine windeln mehr", "windeln sind alle", "mikas jacke ist zu klein", "der Drucker ist kaputt". Not
    "die kinder sind alle" and "der raum ist zu klein": only what a family gets anew."""
    if "?" in text or _is_question(plain.split(), text):
        return False
    if _BROKEN.fullmatch(plain):
        return any(_is_noun(word) for word in things)
    return bool(_NO_MORE.fullmatch(plain) or _RUN_OUT.fullmatch(plain)) and any(map(_is_ware, things))


def is_need(text: str, people: Sequence[tuple[str, ...]], parents: Sequence[str] = ()) -> bool:
    """Does the family have to get something? "mika braucht neue hausschuhe", "windeln sind alle", "ich muss noch ein
    Heft besorgen", but no other thing that somebody has to do. `parents`: their names; what one of them is said to do
    is none."""
    typed = chat_plans._words(text)
    said, plain = {*typed}, " ".join(typed)
    if not typed or _is_question(typed, text) or _is_half(typed, text):
        return False
    read = matching.read(text, people)
    things = [
        word
        for word in read.things
        if key(word) not in _FOR_MYSELF | _NEEDS and (not key(word).endswith(_REST) or _is_ware(word))
    ]
    if _is_gone(text, plain, things):
        return True
    if not said & _NEEDS or said & _NO_NEED:
        return False
    if read.done or any(one.kind == "participle" for one in read.doings) and said & _IS_DONE:
        return False
    is_thing = any(map(_is_ware, things))
    if said & _NEEDS_IT:
        if _HOW_LONG.search(plain) or _USES.search(plain):
            return False
        is_named = any(_is_noun(word) or word[0].isupper() for word in things)
        return is_thing or (is_named and _has_a_thing(text, read))
    who = "|".join(["mein mann", "meine frau", "papa", "mama", *(re.escape(key(name)) for name in parents)])
    if not said & _GETTING or re.search(rf"\b(?:{who}) {_MUST}\b|\b{_MUST} (?:{who})\b", plain):
        return False
    return is_thing or any(_is_noun(word) for word in things)


def reminder_at(when: str, now: datetime, thing: str = "Paket") -> Proposal | None:
    """The reminder of `thing` if `when` is nothing but a time. Only `brain` reads it, as in a sentence of a parent."""
    whole = brain.with_time(when, "", thing, now)
    read = None if whole is None else brain.by_code(whole, now)
    return read.proposal if isinstance(read, brain.Offer) else None


def _with_a_time(text: str, now: int) -> Proposal | None:
    """The reminder in a need that names a time of day: the longest run of words that is one."""
    at, words = datetime.fromtimestamp(now, TZ), text.split()
    for size in range(min(_MOST_WORDS_OF_A_TIME, len(words) - 1), 0, -1):
        for n in range(len(words) - size + 1):
            when = " ".join(words[n : n + size]).strip(" ,.;")
            if reminder_at(when, at) is None:
                continue
            front = words[:n]
            while front and key(front[-1]) in ("bis", "am", "ab", "um", "zum"):
                front.pop()
            return reminder_at(when, at, " ".join([*front, *words[n + size :]]).strip(" ,.;"))
    return None


def once_more(rest: Sequence[str]) -> str:
    """What else a message says, below a reply that asks nothing."""
    return _once_more([one for one in rest if not _is_empty(one)], is_asked=False)


def _once_more(rest: Sequence[str], *, is_asked: bool = True) -> str:
    text = chat_match.THEN_ONCE_MORE_TEXT if is_asked else chat_match.ONCE_MORE_TEXT
    return text.format(pieces=", ".join(map(quote, rest))) if rest else ""


_EMPTY: Final = chat_plans._NOTHING | chat_plans._SAY_YES | chat_plans._PRAISE | _SMALL_TALK
_WAS_NICE: Final = re.compile(
    r"(?:\w+ ){1,4}war(?:en|s)? (?:\w+ )?(?:gut|schoen|toll|super|lustig|lecker|nett|klasse|anstrengend|okay|ok)"
)


def _is_empty(text: str) -> bool:
    """ "danke", "ok super", "schwimmen war gut": nobody misses it."""
    typed = chat_plans._words(text)
    return _WAS_NICE.fullmatch(" ".join(typed)) is not None or {*typed} <= _EMPTY


def matters(text: str, found: chat_match.Unfound | None) -> list[str]:
    """Every part of a message that moss has not dealt with, each once, in the parent's own words. What Claude has taken
    for small talk is none, and without an answer of Claude it is every sentence."""
    left, idle = ((), ()) if found is None else (found.left, found.idle)
    some = list(dict.fromkeys(one for part in left for one in _sentences(part)))
    some = [one for one in some if not any(one != other and one in other for other in some)]
    known = [*some, *idle]
    whole = _sentences(chat_plans._one_form(text))
    lost = [one for one in whole if not any(one in part or part in one for part in known)]
    return [one for one in (*some, *lost) if not _is_empty(one)]


def beside_a_report(conn: sqlite3.Connection, member_id: int, text: str, now: int, found: chat_match.Unfound) -> str:
    """What stood beside something done that moss does not know, below the answer to that."""
    people, rest = _people(conn, member_id), matters(text, found)
    if len(rest) > 1:
        rest = [one for one in rest if not _is_report(matching.read(one, people), chat_plans._WORD.findall(one))]
        return _once_more(rest, is_asked=bool(confirm.asked_at(conn, member_id, now)))
    return ""


def take_up(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    reason: str,
    found: chat_match.Unfound | None,
    *,
    keeps: bool = True,
) -> Taken | None:
    """What nobody has taken: a need becomes a small plan or a reminder, an answer to the questions of today is asked
    about, and the rest may be kept as a thought. `found`: what Claude has said to it, None without an answer of Claude.
    `keeps`: it may become a thought. About health all stays as it was: only that."""
    people, typed = _people(conn, member_id), " ".join(chat_plans._one_form(text).split())
    is_letter = chat_plans._is_long(text) or len(typed) > MOST_CHARS
    parts = matters(text, found)
    is_free = not confirm.asked_at(conn, member_id, now) and not chat_facts.asked_at(conn, member_id, now)
    may_plan = reason not in ("health", "marker", "empty") and not is_letter and is_free
    names = list(chat_plans._names(conn, member_id).values())
    # what moss counts, or can count, is no project
    if may_plan and (short := chat_facts.runs_out(conn, member_id, text, now)) is not None:
        return Taken("\n".join(filter(None, (short[0], once_more(short[1])))))
    if may_plan and (need := next((one for one in parts if is_need(one, people, names)), None)) is not None:
        rest = [one for one in parts if one != need and not _is_only_a_wish(one, people)]
        proposal = None if chat_plans._REGULAR.search(need) else _with_a_time(need, now)
        if proposal is not None and chat_match._CLOCK.search(proposal.text):
            halves = [half.strip(" ,.") for half in re.split(r"\s+und\s+", need)]
            return Taken(f"{TWO_TIMES_TEXT}\n{_once_more([*halves, *rest], is_asked=False)}")
        if proposal is not None:
            return Taken(_once_more(rest), proposal)
        if (planned := chat_plans.small_plan(conn, member_id, need, now, message=typed)) is not None:
            return Taken("\n".join(filter(None, (planned, _once_more(rest)))))
    looked = found is not None and found.about == "other" and not found.is_small_talk
    if looked and may_plan and not _is_asked(conn, member_id, now) and _may_be_an_answer(typed, people):
        # beside a plan for both a present would not be one any more
        if not chat_plans.stays_private(conn, member_id, typed):
            if (asked := chat_plans.ask_where_it_belongs(conn, member_id, typed, now)) is not None:
                return Taken(asked)
    if not keeps:
        return None
    if (offered := offer(conn, member_id, text, now, reason)) is not None:
        return Taken(offered, is_kept=True)
    for part in parts if found is not None and found.new and not is_letter else ():
        if (offered := offer(conn, member_id, part, now, reason)) is not None:
            more = _once_more([one for one in parts if one != part])
            said = "\n".join(filter(None, (PART_IS_NEW_TEXT.format(part=quote(part)), offered, more)))
            return Taken(said, is_kept=True, is_whole_answer=True)
    return None


def _is_only_a_wish(text: str, people: Sequence[tuple[str, ...]]) -> bool:
    """ "sag jonas nichts", "das ist privat": moss has done so."""
    is_wish = (
        chat_plans._for_me(text)[1]
        or chat_plans.asks_for_silence(text)
        or thinking._SECRET.search(thinking._fold(text)) is not None
    )
    return is_wish and not _has_a_thing(text, matching.read(text, people))


def _may_be_an_answer(text: str, people: Sequence[tuple[str, ...]]) -> bool:
    typed = chat_plans._words(text)
    if len(typed) < 2 or _is_question(typed, text) or _is_half(typed, text) or state.command(text) is not None:
        return False
    said = matching.read(text, people)
    if _is_report(said, chat_plans._WORD.findall(text)):
        return False
    known = words.load().known
    is_thing = any(word.capitalize() in known and key(word) not in _SMALL_TALK for word in said.things)
    return is_thing or any(word.isdecimal() for word in typed)


# ---- an offer without its yes ------------------------------------------------------------------------------------


def _lapsed_text(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    lapsed = confirm.lapsed(conn, member_id, now)
    if lapsed is None or _is_asked(conn, member_id, now):
        return None
    text, due_at, other = lapsed
    due, today = datetime.fromtimestamp(due_at, TZ), _day(now)
    days = (due.date() - today).days
    if days in (0, 1):
        day = ("heute", "morgen")[days]
    else:
        day = day_words(due.date(), today)
        day = day.split()[0] if 1 < days < 7 else f"{day},"
    what = quote(text)
    if other is not None:
        what += f" für {chat_back.name_of(conn, member_id, other).replace('dem anderen', 'den anderen')}"
    then = AGAIN_TEXT if due_at > now else TOO_LATE_TEXT
    return LAPSED_TEXT.format(what=what, when=f"{day} {due:%H:%M} Uhr", then=then)


def expired(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """A message of its own while `confirm.lapsed` has an offer. Once it is out, the offer is deleted.

    Not between the quiet hours and the morning: then it stands in the briefing (`daily`). It does not wait for a late
    briefing, the time of the offer could be over by then."""
    at = datetime.fromtimestamp(now, TZ)
    if at.time() < min(scheduler.morning_on(conn, member_id, at.date()), scheduler.MORNING):
        return None
    return _lapsed_text(conn, member_id, now)


# ---- the morning -------------------------------------------------------------------------------------------------


def _all_done(conn: sqlite3.Connection, member_id: int, number: int, plan: Plan, steps: list[Step], now: int) -> str:
    """A sentence that moss understands: the first word of the title with which `chat_match` finds this plan alone, or
    the whole title, else the numbers."""
    names = [*(word for word in matching.read(plan.title).things if word[0].isupper()), plan.title]
    for name in names:
        if chat_match.names_past_plan(conn, member_id, name, now) == number:
            return f"{name} ist erledigt"
    return "erledigt " + " ".join(str(one.id) for one in steps)


def _over_lines(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> tuple[list[Line], frozenset[int]]:
    """The plans whose day is over and that this parent was not asked about, and the steps named there. Not a guessed
    day, not a check-up, and not a date that has moved or was called off."""
    entries = [
        (one.id, one.content)
        for one in memory.entries(conn, member_id, "plan", "active")
        if isinstance(one.content, Plan)
    ]
    told, moved = memory.marks(conn, member_id, "over"), keep.moved(conn, member_id, today)
    said = {(one.old_on, key(one.title)) for one in keep.said_dates(conn, member_id)}
    lines, named = [], set[int]()
    for number, plan in sorted(entries, key=lambda one: (memory.last_day(one[1]), one[0])):
        last = memory.last_day(plan)
        if plan.kind == "checkup" or not plan.target_fixed or not today - LATEST <= last < today:
            continue
        if number in told or number in moved or (plan.target_on, key(plan.title)) in said:
            continue
        steps = [one for one in plan.steps if one.status == "open" and one.due_on <= last]
        if steps:
            when = "gestern" if last == today - timedelta(days=1) else f"am {day_words(last, today)}"
            text = OVER_TEXT.format(
                was=chat_back.ended(f"{quote(plan.title)} war {when}"),
                steps=", ".join(f"{one.id} {quote(one.text)}{chat_dates.whose(conn, member_id, one)}" for one in steps),
                done=_all_done(conn, member_id, number, plan, steps, now),
                number=steps[0].id,
            )
            lines.append(Line(text, number))
            named |= {one.id for one in steps if one.id is not None}
    return lines, frozenset(named)


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """What is still open after the day of a plan, and the offer that lapsed in the night."""
    lines, steps = _over_lines(conn, member_id, today, now)
    lapsed = _lapsed_text(conn, member_id, now)
    if lapsed is not None:
        lines.append(Line(lapsed))

    def sent(shown: tuple[int, ...]) -> None:
        for number in shown:
            memory.set_marker(conn, f"over-{member_id}-{number}", today.isoformat())
        if lapsed is not None:
            confirm.lapse(conn, member_id, now)

    return Part(None, tuple(lines), sends=True, sent=sent, steps=steps) if lines else None


# ---- the parent who has never written ----------------------------------------------------------------------------


def greeting(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """A message of its own before the first morning briefing, for a parent who has never written. It counts as greeted
    then."""
    return None if state.is_greeted(conn, member_id) else GREETING_TEXT
