"""A generated table for `thinking.gift_for`: receiver x helper x occasion x title x both parents listed or not.

Every sentence is built from its parts, so the true receiver is known. Counted are both directions:
unsafe = the present is for a parent, and the rule says "no present" or names only somebody else;
safe side = the present is for somebody else, and the rule keeps it from both parents.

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


@dataclass(frozen=True)
class Row:
    texts: tuple[str, ...]
    receiver: Name | None
    listed: str
    way: str
    who: str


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
                            row = Row((text[:1].upper() + text[1:], about), receiver, listed, way, who)
                            yield row
                            yield replace(row, texts=("Vorbereiten", about, text))


def judge(row: Row) -> str:
    got = thinking.gift_for(row.texts, LISTS[row.listed])
    if row.receiver is None:
        return "right" if got is None else "safe side"
    return "unsafe" if got is None or (got and row.receiver not in got) else "right"


def count() -> tuple[Counter[str], Counter[tuple[str, str, str]]]:
    total: Counter[str] = Counter()
    where: Counter[tuple[str, str, str]] = Counter()
    for row in rows():
        result = judge(row)
        total[result] += 1
        total["for a parent" if row.receiver else "for somebody else"] += 1
        if result != "right":
            where[result, row.listed, f"{row.way}: {row.who}"] += 1
    return total, where


if __name__ == "__main__":
    total, where = count()
    print(dict(total))
    for key, number in sorted(where.items()):
        print(number, *key)
