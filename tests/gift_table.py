"""A generated table for `thinking.gift_for`: receiver x helper x occasion x title x order x both
parents listed or not.

Every sentence is built from its parts, so the true receiver is known. Counted are both directions:
unsafe = the present is for a parent, and the rule says "no present" or names only somebody else;
safe side = the present is for somebody else, and the rule keeps it from both parents.
Both are counted for a part (a step in its plan) and for the whole plan (title and occasion with the order).

    uv run python tests/gift_table.py
"""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace

from thinking_world import ERIKA, JONAS, NAMES

from moss import thinking
from moss.privacy import Name

ONE = tuple(n for n in NAMES if n is not ERIKA)
OPA_JONAS = Name("person", "Opa Jonas", (), "verwandte", None)
LISTS = {"both": NAMES, "one": ONE, "same first name": (*NAMES, OPA_JONAS)}
# (as the receiver behind "für", as the owner of a feast or None, the parent or None for somebody else)
PARENTS = [("Erika", "Erika", ERIKA), ("die liebe Erika Muster", "Erika Muster", ERIKA), ("Jonas", "Jonas", JONAS)]
PARENTS += [("Papa", "Papa", JONAS), ("Mama", "Mama", ERIKA), ("dich", None, ERIKA), ("meine Frau", None, ERIKA)]
OTHERS = [("Mika", "Mika", None), ("die Kinder", None, None), ("Oma Erna", "Oma Erna", None)]
OTHERS += [("Frau Sommerfeld", "Frau Sommerfeld", None), ("die Erzieherinnen der Kita", None, None)]
HELPERS = ("", "mit Mika ", "mit den Kindern ", "mit Oma Erna ", "in der Kita ", "mit Frau Sommerfeld ")
SENTENCES = {
    "for": "{gift} für {who} {helper}{verb}",
    "for, first": "Für {who} {helper}{gift_low} {verb}",
    "helper first": "{helper_up}{gift_low} für {who} {verb}",
    "after another": "Für Mika ist alles da, {gift_low} für {who} {helper}{verb}",
    "comma": "Geschenk für Mika besorgen, {gets} auch eins",
    "feast": "{gift} {helper}{verb}",
}
GIFTS = (("Geschenk", "ein Geschenk"), ("Überraschung", "eine Überraschung"))
TITLES = ("Weihnachten", "Vorbereitung", "Abend zu Hause", "Geburtstag von {owner}", "{owner_s} Geburtstag feiern")


# what the parent wrote; only the last ones name who gets it
ORDERS = {
    "no order": "",
    "general": "{about} planen, Geschenke besorgen",
    "general, helper": "{about} planen: Überraschung und Geschenke besorgen und mit Oma Erna aufteilen",
    "named": "{about} planen, Geschenk für {who} besorgen",
    "named, second": "Für Mika ist alles da. Überraschung für {who} planen",
}


@dataclass(frozen=True)
class Row:
    texts: tuple[str, ...]
    receiver: Name | None
    listed: str
    way: str
    who: str
    way_of_order: str = "no order"
    order: str = ""
    title: str = ""


def rows() -> Iterator[Row]:
    for listed in LISTS:
        for who, owner, receiver in PARENTS + OTHERS:
            for way, sentence in SENTENCES.items():
                for title in TITLES:
                    if "{owner" in title and owner is None or way == "feast" and "{owner" not in title:
                        continue
                    for helper in HELPERS if way != "comma" else HELPERS[:1]:
                        for gift, gift_low in GIFTS:
                            text = sentence.format(
                                gift=gift,
                                gift_low=gift_low,
                                who=who,
                                gets="du bekommst" if who == "dich" else f"{who} bekommt",
                                helper=helper,
                                helper_up=helper[:1].upper() + helper[1:],
                                verb="besorgen",
                            )
                            owner_s = f"{owner}" if str(owner).endswith("s") else f"{owner}s"
                            about = title.format(owner=owner, owner_s=owner_s)
                            for name, order in ORDERS.items():
                                texts = (text[:1].upper() + text[1:], about)
                                typed = order.format(about=about, who=who)
                                row = Row(texts, receiver, listed, way, who, name, typed, about)
                                yield row
                                if not order:
                                    yield replace(row, texts=("Vorbereiten", about, text))


def judge(row: Row, texts: tuple[str, ...], receiver: Name | None) -> str:
    got = thinking.gift_for(texts, LISTS[row.listed], order=[row.order])
    if receiver is None:
        return "right" if got is None else "safe side"
    return "unsafe" if got is None or (got and receiver not in got) else "right"


Where = tuple[str, str, str, str, str]


def count() -> tuple[Counter[tuple[str, str]], Counter[Where]]:
    total: Counter[tuple[str, str]] = Counter()
    where: Counter[Where] = Counter()
    seen: set[tuple[str, ...]] = set()
    for row in rows():
        levels = [("part", row.texts, row.receiver)]
        if row.order:  # the whole plan is a present for a parent only if the order or the title says so
            named = row.way_of_order.startswith("named") or "Geburtstag" in row.title
            key = (row.title, row.order, row.listed)
            if key not in seen:
                levels.append(("plan", (row.title,), row.receiver if named else None))
            seen.add(key)
        for level, texts, receiver in levels:
            result = judge(row, texts, receiver)
            total[level, result] += 1
            total[level, "for a parent" if receiver else "for somebody else"] += 1
            if result != "right":
                where[level, result, row.listed, row.way_of_order, f"{row.way}: {row.who}"] += 1
    return total, where


if __name__ == "__main__":
    total, where = count()
    for (level, what), number in sorted(total.items()):
        print(level, what, number)
    for key, number in sorted(where.items()):
        print(number, *key, sep=" | ")
