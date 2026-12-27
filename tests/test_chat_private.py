"""Part W9-9: a reminder a parent wants to keep ("privat: …") never stands in a list for Claude, whatever became of it.

All through `chat.respond` with a scripted Claude. The double reads every request as a whole, and the same words without
"privat" stand in it: so it would see them. The family is made up.
"""

from typing import Any

from test_chat_assign import FED, FOOD, JONAS, Talk, home, parts  # noqa: F401
from test_chat_match import ANNA, Home
from test_chat_wishes import UNCLEAR, new

from moss.brain import Reading

ME = "Erinnere mich morgen um 9 Uhr an Gutschein kaufen{p}"
WANTED = Reading("erinnerung", None, "gutschein fürs thermalbad")
WAYS: dict[
    str, tuple[Any, ...]
] = {  # the messages, a tuple where Claude has to say something first, and lines of the first reply
    "by the code": (ME, "ja"),
    "by Claude, without a time": (("{q}hochzeitstag, gutschein fürs thermalbad besorgen", WANTED), "morgen um 9", "ja"),
    "day and hour apart": (("{q}hochzeitstag, gutschein fürs thermalbad besorgen", WANTED), "morgen", "9", "ja"),
    "in a new sentence": (("{q}hochzeitstag, gutschein fürs thermalbad besorgen", WANTED), ME.format(p=""), "ja"),
    "a need with a time": (("{q}ich muss noch morgen um 9 uhr einen gutschein besorgen", UNCLEAR, new), "ja"),
    "the second of two": (*(ME.format(p="") + " und um 17 Uhr an Ben abholen{p}", "<2", "ja", "<1", "ja"),),
    "moved": (ME, "ja", "verschieb gutschein auf freitag"),
    "moved twice": (ME, "ja", "verschieb gutschein auf freitag", "verschieb gutschein auf samstag"),
    "ordered, and asked whether it is there": (ME, "ja", "gutschein ist bestellt", "ja"),
    "handed over": (ME, "ja", "gutschein soll jonas kaufen", "ja"),
    "for the other parent": ("Erinnere Jonas morgen um 9 Uhr an Gutschein kaufen{p}", "ja"),
}


def go(h: Home, way: tuple[Any, ...], *, is_private: bool) -> None:
    p, q = (", nur für mich", "privat: ") if is_private else ("", "")
    said, first = "", list[str]()
    for one in way:
        text, *script = (one,) if isinstance(one, str) else one
        text = first[int(text[1:])] if text.startswith("<") else text.format(p=p, q=q)
        said = Talk(h, *script).say(text)
        first = first or said.splitlines()
    assert h.conn.execute("SELECT count(*) FROM pending").fetchone() == (0,), said


def requests(h: Home) -> str:
    """All that leaves for a message of each parent about something else, and it does leave."""
    bodies = []
    for who in (ANNA, JONAS):
        t = Talk(h, FED, parts(("unklar", None, [], FOOD, None, None)))
        t.say(FOOD, who)
        assert t.runs == ["verstehen", "zuordnen"]
        bodies += [call.body.decode() for call in t.claude.calls]
    return "\n".join(bodies).lower()


def test_a_private_reminder_is_in_no_request_whichever_way_it_came(home: Any) -> None:  # noqa: F811
    seen = {}
    for way, messages in WAYS.items():
        for is_private in (False, True):
            go(h := home(), messages, is_private=is_private)
            seen[way, is_private] = "gutschein" in requests(h)
    assert seen == {(way, is_private): not is_private for way in WAYS for is_private in (False, True)}
