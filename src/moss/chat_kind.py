"""A kind word to moss, and a kind word back (part W9-8): a greeting, thanks, "bin wieder da", "was kannst du?".

- Only the whole message. "danke, und denk an den Turnbeutel" goes on as if this file did not exist: every word of a
  message has to belong to the form.
- It is read before the answers to a plan, so that thanks are never kept as one, and it ends no talk.
- Nothing goes to Claude, and moss asks nothing back. The one exception is the journey of the writer: "bin wieder da"
  ends it, after the same yes as `Vergiss`.
"""

import re
import sqlite3
from datetime import datetime
from typing import Final

from moss import chat_facts, chat_family, chat_known, chat_plans, keep
from moss.cli_text import STILL_ASKED_TEXT
from moss.scheduler import TZ

HELLO_TEXT: Final = "Hallo! Schreib mir einfach, was ansteht."
DAY_HELLO_TEXT: Final = "Guten {part}! Schreib mir einfach, was ansteht."
BYE_TEXT: Final = "Bis bald! Ich denke weiter mit."
NIGHT_TEXT: Final = "Gute Nacht! Ich denke weiter mit."
THANKS_TEXT: Final = "Gern, dafür bin ich da."
BACK_TEXT: Final = "Schön, dass du wieder da bist!"
WHAT_I_DO_TEXT: Final = (
    "Ich denke für euch voraus und erinnere euch an das, was ansteht. Zum Beispiel: plane "
    "Sommerfest am 5. Juli. Oder: Erinnere mich morgen um 15 Uhr an das Paket. Alles, was geht, "
    "zeigt: Hilfe"
)

# All in the form of `chat_plans.key`, without signs.
_TO_MOSS: Final = r"(?: (?:moss|zusammen|ihr|du|da|mal|wieder))*"
_HELLO: Final = re.compile(
    rf"(?:na )?(?:hallo|hallihallo|halloechen|hi|hey|hej|moin(?: moin)?|servus|gruess (?:dich|euch|gott)){_TO_MOSS}"
)
_DAY_HELLO: Final = re.compile(
    rf"(?:(?:hallo|hi|hey) )?(?:moss )?(?:schoenen )?guten (?P<part>morgen|tag|abend){_TO_MOSS}"
)
_BYE: Final = re.compile(rf"(?:tschuess|tschau|ciao|bis bald|mach s gut|schoenen (?:tag|abend)(?: noch)?){_TO_MOSS}")
_NIGHT: Final = re.compile(rf"(?:gute nacht|schlaf gut){_TO_MOSS}")
_THANKS: Final = frozenset(("danke", "dank", "dankeschoen", "merci"))
_BESIDE_THANKS: Final = _THANKS | chat_plans._set(
    """vielen lieben liebe herzlichen herzlich schoenen besten tausend dir euch moss sehr so das hilft hat mir uns echt
    wirklich total voll richtig gerade geholfen super toll klasse prima spitze lieb nett von war ist ganz schoen hey"""
)
_HELPS: Final = re.compile(
    r"(?:(?:super|toll|klasse|prima) )?das (?:hilft|hat) (?:mir|uns)(?: (?:echt|wirklich|sehr|total|richtig|gerade))*"
    r"(?: (?:weiter|geholfen))?(?: moss)?"
)
_BACK: Final = re.compile(
    r"(?:(?:so|hallo|hi|hey|moss) )*(?:ich |wir )?(?:bin|sind) (?:(?:jetzt|nun|endlich) )*wieder (?:da|zurueck|hier"
    r"|daheim|zu ?hause|im lande)(?: moss)?"
)
_WHAT_YOU_DO: Final = re.compile(
    r"(?:(?:und|na|hallo|hi|hey|moss|sag mal) )*(?:was (?:kannst|koenntest|machst|tust) du|was kann moss"
    r"|(?:wer|was) bist du|wofuer bist du(?: da| gut)?)"
    r"(?: (?:eigentlich|denn|so|alles|jetzt|noch|hier|gerade|moss|fuer (?:mich|uns)|den ganzen tag|die ganze zeit))*"
)


def _is_thanks(words: list[str]) -> bool:
    return not _THANKS.isdisjoint(words) and {*words} <= _BESIDE_THANKS


def is_polite(text: str) -> bool:
    return _polite(chat_plans._words(text)) is not None


def is_greeting(text: str) -> bool:
    """A hello, "bin wieder da" or "was kannst du", and nothing else."""
    said = " ".join(chat_plans._words(text))
    return any(form.fullmatch(said) for form in (_BACK, _WHAT_YOU_DO, _DAY_HELLO, _HELLO))


def _polite(words: list[str]) -> str | None:
    """To thanks and a goodbye. They mean the same whatever moss has asked."""
    said = " ".join(words)
    if _is_thanks(words) or _HELPS.fullmatch(said):
        return THANKS_TEXT
    if _NIGHT.fullmatch(said):
        return NIGHT_TEXT
    return BYE_TEXT if _BYE.fullmatch(said) else None


def while_asked(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """`claim` while a question about the family is open: thanks and a goodbye are no name of a school, and the question
    stays. None: not ours."""
    kind = _polite(chat_plans._words(text))
    if kind is None or not chat_family.is_asking(conn, member_id, now):
        return None
    asked = chat_family.ask_for_the_yes(conn, member_id, now)
    return f"{kind} {STILL_ASKED_TEXT}" if asked is None else f"{kind}\n{asked}"


def claim(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """The kind word back to a message that is nothing else. None: not ours."""
    words = chat_plans._words(text)
    said = " ".join(words)
    if (kind := _polite(words)) is not None:
        return kind
    if _BACK.fullmatch(said):
        return _welcome_back(conn, member_id, now)
    if _WHAT_YOU_DO.fullmatch(said):
        return WHAT_I_DO_TEXT
    day = _DAY_HELLO.fullmatch(said)
    if day is None and not _HELLO.fullmatch(said):
        return None
    # the first questions, as after "Hallo", but not while the next message can be the answer to a plan
    if chat_family.has_basic_questions(conn, member_id) and not chat_plans.in_talk(member_id, now):
        return chat_facts.claim(conn, member_id, "Hallo", now, None, None)
    return HELLO_TEXT if day is None else DAY_HELLO_TEXT.format(part=day["part"].capitalize())


def _welcome_back(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    """Only the own journey, and only one that runs today."""
    today = datetime.fromtimestamp(now, TZ).date()
    running = [one for one in keep.absences(conn, member_id, today, today) if one.member_id == member_id]
    if not running:
        return BACK_TEXT
    wish = chat_facts.ForgetWish(entry=running[0].number)
    return f"{BACK_TEXT} {chat_known.ask_to_forget(conn, member_id, wish, now).text}"
