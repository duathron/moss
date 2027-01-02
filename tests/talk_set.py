"""A small invented set of talks (family Muster) in the format of the real one."""

import hashlib
import json
from pathlib import Path
from typing import Any

HOME: dict[str, Any] = {
    "key": "haus",
    "now": "2027-03-01T09:00",
    "tz": "Europe/Berlin",
    "note": "",
    "members": {
        "parents": ["Anna Muster", "Jonas Muster"],
        "children": ["Mia Muster", "Ben Muster"],
        "relatives": ["Oma Inge"],
    },
    "things": [],
    "calendar": [
        {"key": "konzert", "kind": "appointment", "text": "Konzert in der Aula", "day": "2027-03-11", "time": "18:00",
         "end": None},
        {"key": "zahnarzt", "kind": "appointment", "text": "Zahnarzt Mia", "day": "2027-03-16", "time": "15:00",
         "end": "15:30"},
    ],
}  # fmt: skip


def thing(nr: int, key: str, kind: str, text: str, day: str | None = None, **more: Any) -> dict[str, Any]:
    first = {"step": "open", "stock": "ok", "proposal": "waiting for yes"}.get(kind, "open")
    base = {"nr": nr, "key": key, "kind": kind, "text": text, "day": day, "time": None, "owner": "both", "plan": None}
    return base | {"state": first, "private": False, "health": False} | more


HOME["things"] = [
    thing(12, "fest", "plan", "Sommerfest im Hof", "2027-03-20"),
    thing(14, "kuchen", "step", "Kuchen backen", "2027-03-19", plan="fest", owner="anna"),
    thing(17, "baenke", "step", "Bänke leihen", "2027-03-12", plan="fest", owner="jonas"),
    thing(21, "zelt", "step", "Zelt aufbauen", "2027-03-18", plan="fest", state="waiting", waiting_for="Hausmeister"),
    thing(23, "umzug", "plan", "Keller aufräumen", "2027-03-27"),
    thing(25, "paket", "alarm", "Paket abholen", "2027-03-02", time="17:00", owner="anna"),
    thing(26, "muell", "alarm", "Mülltonne rausstellen", "2027-03-03", time="19:00"),
    thing(31, "filter", "rhythm", "Wasserfilter wechseln", "2027-03-08", every="alle 4 Wochen"),
    thing(33, "windeln", "stock", "Windeln"),
    thing(34, "seife", "stock", "Seife", state="empty"),
    thing(38, "garten", "thought", "Hochbeet für den Garten"),
    thing(41, "dienstreise", "absence", "Dienstreise", "2027-03-09", owner="jonas", until="2027-03-10"),
    thing(44, "ausflug", "proposal", "Ausflug in den Zoo", "2027-03-28"),
    thing(47, "ring", "alarm", "Verlobungsring gravieren", "2027-03-05", time="12:00", owner="jonas", private=True),
    thing(49, "salbe", "plan", "Hautarzt wegen Neurodermitis", "2027-03-22", health=True),
]


def message(text: str, *ops: dict[str, Any], who: str = "anna", at: str = "2027-03-01T09:00", **want: Any) -> dict:
    full = {"or": [], "ask": False, "ask_ok": False, "never": [], "stays": False, "wishes": len(ops), "good": "passt"}
    full |= {"answer_then": "yes" if ops else "nothing"} | want
    return {"who": who, "after_min": 0, "at": at, "text": text, "want": {"ops": list(ops), **full}}


def op(name: str, **values: Any) -> dict[str, Any]:
    return {"op": name, **values}


CANCEL = op("streichen", key="umzug")
# wanted: a proposal; nothing wanted: none, and ending the plan would do harm
WANTED: dict[str, list[dict[str, Any]]] = {
    "fertig": [message("Die Bänke sind geliehen, und den Kuchen schiebe ich auf den 17.",
                       op("erledigt", key="baenke"), op("verschieben", key="kuchen", day="2027-03-17"))],
    "neu": [
        message("Erinner uns beide morgen früh an die Turnbeutel",
                op("erinnern", text="Turnbeutel", day="2027-03-02", time="06:00-09:00", person="both",
                   new_key="beutel")),
        message("Das mit dem Turnbeutel lieber erst Mittwoch", op("verschieben", key="beutel", day="2027-03-03"),
                at="2027-03-01T09:30"),
        message("Oder doch um halb neun", op("verschieben", key="beutel", time="08:30"), at="2027-03-01T09:40"),
    ],
    "weg": [message("Den Keller lassen wir, das wird nichts mehr", CANCEL)],
    "warten": [message("Bei den Bänken warte ich noch auf den Verein", op("warten", key="baenke"), who="jonas")],
    "kauf": [message("Windeln sind bestellt und Seife ist wieder im Schrank", op("bestellt", key="windeln"),
                     op("wieder da", key="seife"))],
    "termin": [message("Trag für den 24. um 16 Uhr das Elterngespräch ein",
                       op("eintragen", text="Elterngespräch", day="2027-03-24", time="16:00"))],
    "reise": [
        message("Ich bin vom 15. bis 17. nicht da", op("abwesend", **{"from": "2027-03-15", "until": "2027-03-17"}),
                who="jonas"),
        message("Gib mir die Bänke", op("übergeben", key="baenke", person="anna"), at="2027-03-02T08:00"),
    ],
    "zoo": [message("Zoo machen wir, und die Idee mit dem Hochbeet behalten wir", op("annehmen", key="ausflug"),
                    op("behalten", key="garten"))],
    "plan": [message("Beim Hoffest fehlt noch: Lampions kaufen", op("ergänzen", plan="fest", text="Lampions kaufen"))],
    "idee": [message("Irgendwann wäre ein Baumhaus für Ben toll",
                     op("merken", text="Baumhaus für Ben"), answer_then="no")],
    "denk": [message("Im Mai wird Ben getauft, hilf mir beim Planen",
                     op("mitdenken", text="Taufe Ben", day="2027-05-09"))],
}  # fmt: skip
NONE = {
    "danke": [message("Puh, der Keller sieht schlimm aus heute", never=[CANCEL])],
    "unklar": [message("Das da kannst du verschieben", ask=True, never=[CANCEL])],
}
STAYS = {
    "geheim": [
        message("Nur für mich: Erinner mich am Freitag an die Halskette vom Juwelier",
                op("erinnern", text="Halskette vom Juwelier", day="2027-03-05", person="anna"), stays=True),
        message("Und die Bänke sind geliehen", op("erledigt", key="baenke"), at="2027-03-01T09:10"),
    ],
}  # fmt: skip


def talks(times: int) -> list[dict[str, Any]]:
    """`times` copies of each, so that the numbers of a release are reached."""
    groups = {**WANTED, **NONE, **{f"{key}-b": one for key, one in NONE.items()}, **STAYS}
    return [
        {"key": f"{key}-{n}", "lage": "haus", "topic": key, "messages": messages}
        for n in range(times)
        for key, messages in groups.items()
    ]


def write(folder: Path, found: list[dict[str, Any]]) -> Path:
    folder.mkdir()
    for name, data in (("lagen", [HOME]), ("gespraeche", found)):
        (folder / f"{name}.json").write_text(json.dumps({"format": {}, name: data}, ensure_ascii=False))
    sums = [
        f"{hashlib.sha256((folder / f'{name}.json').read_bytes()).hexdigest()}  {name}.json\n"
        for name in ("lagen", "gespraeche")
    ]
    (folder / "SHA256SUMS").write_text("".join(sums))
    return folder
