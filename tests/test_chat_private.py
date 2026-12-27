"""Part W9-9: a reminder a parent wants to keep ("privat: …") never stands in a list for Claude, whatever became of it.

All through `chat.respond` with a scripted Claude. The double reads every request as a whole, and the same words without
"privat" stand in it: so it would see them. The family is made up.
"""

from contextlib import suppress
from datetime import timedelta
from typing import Any

from test_chat_assign import FED, FOOD, JONAS, Talk, home, parts  # noqa: F401
from test_chat_match import ANNA, Home
from test_chat_wishes import UNCLEAR, new

from moss import confirm
from moss.brain import Reading
from moss.parse import Proposal

ME = "Erinnere mich morgen um 9 Uhr an Gutschein kaufen{p}"
AT_TEN = "Erinnere mich morgen um 10 Uhr an Gutschein kaufen"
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
    "offered with another time": (ME, AT_TEN, "ja"),
    "refused, then with another time": (ME, "nein", AT_TEN, "ja"),
    "said before the yes": (ME.format(p=""), "{w}", "ja"),
    "said after the yes": (ME.format(p=""), "ja", "{w}"),
    "for the other parent": ("Erinnere Jonas morgen um 9 Uhr an Gutschein kaufen{p}", "ja"),
}


def go(h: Home, way: tuple[Any, ...], *, is_private: bool) -> None:
    p, q, w = (", nur für mich", "privat: ", "sag jonas nichts davon") if is_private else ("", "", "ja")
    said, first = "", list[str]()
    for one in way:
        text, *script = (one,) if isinstance(one, str) else one
        text = first[int(text[1:])] if text.startswith("<") else text.format(p=p, q=q, w=w)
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


ONLY_YOU = "Nur für dich."


def test_moss_says_so_when_it_keeps_a_reminder_private(home: Any) -> None:  # noqa: F811
    for before, thing, is_private in (
        ("", "Gutschein kaufen, nur für mich", True),
        ("", "Gutschein kaufen, privt", True),
        ("", "Gutschein kaufen, priwat!", True),
        ("Private ", "Gutschein kaufen", True),
        ("", "Gutschein kaufen, nicht für jonas", True),
        ("", "Gutschein kaufen, ohne dass jonas es merkt", True),
        ("", "Gutschein kaufen, das geht nur mich was an", True),
        ("", "Gutschein kaufen", False),
        ("", "Kostüm für den Pirat kaufen", False),
        ("", "Buch vom Pirat", False),
        ("", "die private Krankenkasse anrufen", False),
        ("", "die Privatstunde absagen", False),
        ("", "das Paket, nicht für ben", False),
    ):
        text = f"{before}Erinnere mich morgen um 9 Uhr an {thing}"
        t = Talk(home(), Reading("erinnerung", "morgen um 9 Uhr", "Gutschein kaufen"))
        asked, saved = t.say(text), t.say("ja")
        assert "Richtig?" in asked and saved.startswith("Gespeichert"), (text, asked)
        assert (ONLY_YOU in asked, ONLY_YOU in saved) == (is_private, is_private), (text, asked, saved)
    t = Talk(home())  # the other parent will read this one
    assert "für dich" not in (t.say("Erinnere Jonas morgen um 9 Uhr an Gutschein kaufen, nur für mich") + t.say("ja"))


def test_only_the_offer_or_the_reminder_that_is_meant_becomes_private(home: Any) -> None:  # noqa: F811
    def private(h: Home) -> list[str]:
        return [text for (text,) in h.conn.execute("SELECT text FROM reminder WHERE private ORDER BY id")]

    t = Talk(h := home())
    for thing in ("Brot holen", "Gutschein kaufen"):
        t.say(f"Erinnere mich morgen um 9 Uhr an {thing}")
        t.say("ja")
    assert t.say("das ist privat") == "Gut, die Erinnerung „Gutschein kaufen“ ist nur für dich."
    assert private(h) == ["Gutschein kaufen"] and t.runs == []
    # one about something else, and one long after the no
    for later, thing in ((0, "Brot holen"), (11, "Gutschein kaufen")):
        t = Talk(h := home())
        t.say(ME.format(p=", nur für mich"))
        t.say("nein")
        h.now += timedelta(minutes=later)
        assert "Richtig?" in (said := t.say(f"Erinnere mich morgen um 10 Uhr an {thing}")) and ONLY_YOU not in said
    # with nothing it could mean: no list goes to Claude, as it does with another message
    for before, text, runs in (
        ((), "das ist privat", []),
        ((), "das ist schade", ["verstehen", "zuordnen"]),
        ((ME.format(p=""), "ja", "11"), "das ist privat", []),
        (("Erinnere Jonas morgen um 9 Uhr an Gutschein kaufen", "ja"), "das ist privat", []),
    ):
        t = Talk(h := home(), UNCLEAR, new)
        for one in before:
            if one == "11":
                h.now += timedelta(minutes=11)
            else:
                t.say(one)
        said = t.say(text)
        assert (private(h), t.runs, "ist nur für dich" in said) == ([], runs, False), (before, text, said)
    # the question for the time of a private one is only of now
    for later, is_private in ((0, True), (11, False)):
        t = Talk(h := home(), WANTED)
        assert t.say("privat: hochzeitstag, gutschein fürs thermalbad besorgen").startswith("Wann soll ich")
        h.now += timedelta(minutes=later)
        assert (ONLY_YOU in t.say("Erinnere mich morgen um 9 Uhr an Brot holen")) is is_private, later
    # an offer that comes back after an error is still private
    t = Talk(h := home())
    t.say(ME.format(p=", nur für mich"))
    with suppress(ZeroDivisionError), confirm.undone_on_error(h.conn, ANNA):
        confirm.offer(h.conn, ANNA, Proposal(h.now + timedelta(days=1), "Brot"), int(h.now.timestamp()))
        raise ZeroDivisionError
    assert "Gutschein" in t.say("ja") and len(private(h)) == 1


def test_nothing_regular_and_no_stock_is_kept_for_one_parent(home: Any) -> None:  # noqa: F811
    for text, is_private in (
        ("privat: jeden montag thermalbad", True),
        ("jeden montag thermalbad, geheim", True),
        ("jeden montag thermalbad", False),
        ("privat: Hafermilch: 6 Packungen, 1 am Tag", True),
        ("Hafermilch: 6 Packungen, 1 am Tag", False),
        ("Überraschungseier: 40 Stück, 2 am Tag", False),
    ):
        h = home()
        said = Talk(h, UNCLEAR, new).say(text)
        is_refused = "könnt ihr immer beide lesen" in said and said.endswith("an …, nur für mich")
        stored = h.conn.execute("SELECT count(*) FROM entry WHERE id > ?", (h.bin,)).fetchone() != (0,)
        assert (is_refused, stored) == (is_private, not is_private), (text, said)
