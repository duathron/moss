"""Which stored thing a sentence in a parent's own words is about (part W8-0m): "futter is bestelt", "Schuhe hab ich".

Text and candidates go in, hits come out: no database, no clock, nothing is changed and nothing is asked. What a
sentence reports, and whether moss acts or asks, is for the caller. In doubt a hit is loose: a wrong tick is worse than
a question. Do not import it from `chat_plans` or from anything that `chat_plans` imports: that would be a circle.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import cache
from itertools import pairwise
from typing import Final, Literal

from moss import words
from moss.chat_plans import (
    _BEHIND_FOR,
    _COMMON,
    _EMPTY_WORDS,
    _PLACES,
    _SAY_DO,
    _SAY_DONE,
    _WORD,
    _is_slip,
    _one_form,
    _set,
    _stem,
    key,
)

Kind = Literal["participle", "infinitive", "present", "state"]
Role = Literal["for", "doer", "named"]
Fit = Literal["same", "alike", "open", "other"]


@dataclass(frozen=True, repr=False)
class Doing:
    """A word for what is done. `verb` is None for a state ("raus"). `also_present`: "bestellt" may be "Jonas bestellt"
    too. `slip`: it was read through a typing mistake."""

    typed: str
    kind: Kind
    verb: str | None
    groups: frozenset[str]
    also_present: bool = False
    slip: bool = False


@dataclass(frozen=True, repr=False)
class Mention:
    """A person in a sentence. `who`: the place in `people`, or -1 for a word like "Oma" that is not in it."""

    typed: str
    role: Role
    who: int
    name: str = field(default="")  # in the form of `key`; what `who` cannot tell apart


@dataclass(frozen=True, repr=False)
class _Thing:
    typed: str
    key: str
    stem: str


@dataclass(frozen=True, repr=False)
class Said:
    """A sentence, read. `done`: it has "erledigt", "fertig", "gemacht" or the like, which fit every activity."""

    things: tuple[str, ...]
    doings: tuple[Doing, ...]
    done: bool
    people: tuple[Mention, ...]
    _things: tuple[_Thing, ...]
    _family: tuple[tuple[str, ...], ...]
    _numbers: tuple[str, ...]


@dataclass(frozen=True, repr=False)
class Candidate:
    """`text`: the step, reminder, stock, rhythm or appointment. `title`: the plan it belongs to."""

    text: str
    title: str = ""


@dataclass(frozen=True, repr=False)
class Hit:
    """`place`: in the candidates. `left`: words and numbers of the sentence that the candidate does not explain.
    `left_people`: the same for persons that may be the doer ("den Kuchen macht Jonas"). `fit`: what is said to be done
    against what the candidate is about; "open" if one of them names nothing. `told`: the sentence
    has the participle of exactly this activity. `doing`: the activity of the candidate. `where`: "title" if only its
    plan is named, "doing" if only its activity is ("überwiesen")."""

    place: int
    exact: bool
    left: tuple[str, ...]
    left_people: tuple[str, ...]
    fit: Fit
    told: bool
    doing: Doing | None
    where: Literal["text", "title", "doing"]
    # Words of the sentence, for `pick`: they stand in the candidate as they are, or only as the end of a longer one.
    _literal: frozenset[str] = frozenset()
    _longer: frozenset[str] = frozenset()
    _is_all: bool = False  # the candidate names nothing beside the sentence
    _is_sure: bool = False  # every word of the sentence names something of it, and none only may

    @property
    def is_clean(self) -> bool:
        return self.exact and not self.left and not self.left_people


# ---- activities --------------------------------------------------------------------------------------------------

# Group, then the verbs whose effect is the same. "ab|holen": the first part can stand alone. Behind the participles, in
# brackets, forms of the present that no rule makes.
_TABLE: Final = """
get: kaufen gekauft; ein|kaufen eingekauft; nach|kaufen nachgekauft; besorgen besorgt; holen geholt; ab|holen abgeholt;
  bestellen bestellt; nach|bestellen nachbestellt
pay: bezahlen bezahlt; zahlen gezahlt; überweisen überwiesen
send: verteilen verteilt; aus|teilen ausgeteilt; verschicken verschickt; schicken geschickt; ab|schicken abgeschickt;
  ab|geben abgegeben (gibt gib); mit|geben mitgegeben (gibt gib); ein|reichen eingereicht;
  ein|werfen eingeworfen (wirft)
out: raus|stellen rausgestellt; raus|bringen rausgebracht; raus|tragen rausgetragen (trägt);
  runter|bringen runtergebracht
book: buchen gebucht; reservieren reserviert
arrange: vereinbaren vereinbart; aus|machen ausgemacht
ask: an|fragen angefragt; nach|fragen nachgefragt; fragen gefragt
call: an|rufen angerufen; telefonieren telefoniert
enrol: an|melden angemeldet
enter: ein|tragen eingetragen (trägt)
cancel: ab|sagen abgesagt; ab|melden abgemeldet; kündigen gekündigt; stornieren storniert
return: zurück|geben zurückgegeben (gibt gib); zurück|schicken zurückgeschickt; zurück|bringen zurückgebracht;
  um|tauschen umgetauscht
bring: bringen gebracht; hin|bringen hingebracht; weg|bringen weggebracht
along: mit|bringen mitgebracht; mit|nehmen mitgenommen (nimmt nimm)
clean: putzen geputzt; reinigen gereinigt; wischen gewischt
tidy: auf|räumen aufgeräumt
wash: waschen gewaschen (wäscht)
bake: backen gebacken (bäckt)
cook: kochen gekocht
pack: packen gepackt; ein|packen eingepackt; verpacken verpackt
sign: unterschreiben unterschrieben
fill: aus|füllen ausgefüllt
write: schreiben geschrieben
print: drucken gedruckt; aus|drucken ausgedruckt
paint: streichen gestrichen
mend: reparieren repariert; flicken geflickt
craft: basteln gebastelt (bastle); nähen genäht; bauen gebaut
invite: ein|laden eingeladen (lädt)
prepare: vor|bereiten vorbereitet
read: lesen gelesen (liest lies); vor|lesen vorgelesen (liest lies)
water: gießen gegossen
swap: wechseln gewechselt (wechsle); aus|tauschen ausgetauscht
lend: leihen geliehen; aus|leihen ausgeliehen
measure: messen gemessen (misst)
cut: schneiden geschnitten; mähen gemäht
come: kommen gekommen
"""
# Words for a result. "raus" is a letter or a bin.
_STATES: Final = {
    "raus": frozenset({"send", "out"}),
    "draussen": frozenset({"out"}),
    "sauber": frozenset({"clean", "tidy", "wash"}),
}


def _stem_of(infinitive: str) -> str:
    return infinitive[:-2] if infinitive.endswith("en") else infinitive[:-1]


def _present(infinitive: str) -> list[str]:
    stem = _stem_of(infinitive)
    ends = ("e", "et", "est") if stem.endswith(("d", "t")) else ("e", "t", "st")
    # Not "buch", "koch", "druck": those are things first.
    bare = [stem] if stem in {"kauf", "besorg", "hol", "bestell", "bezahl", "back", "pack", "bring", "stell"} else []
    return [*(stem + end for end in ends), *bare]


def _read_table() -> tuple[dict[str, Doing], dict[str, list[tuple[str, Doing]]]]:
    """Every form, and for the verbs that come apart: the form in front -> what stands behind and what it means."""
    forms: dict[str, Doing] = {}
    apart: dict[str, list[tuple[str, Doing]]] = {}
    entries = [
        (group.strip(), entry.split())
        for group, _, verbs in (line.partition(":") for line in _TABLE.replace("\n  ", " ").strip().splitlines())
        for entry in verbs.split(";")
    ]
    for group, (written, participle, *others) in entries:
        particle, _, base = written.rpartition("|")
        particle, base, participle = key(particle), key(base), key(participle)
        verb, groups = particle + base, frozenset({group})
        now = [*_present(base), *(key(w.strip("()")) for w in others)]
        for form in now:
            doing = Doing(particle + form, "present", verb, groups)
            forms.setdefault(particle + form, doing)
            if particle:
                apart.setdefault(form, []).append((particle, doing))
        for infinitive in (verb, f"{particle}zu{base}" if particle else verb):
            forms[infinitive] = Doing(infinitive, "infinitive", verb, groups)
        forms[participle] = Doing(participle, "participle", verb, groups, also_present=participle in now)
    return forms, apart


_FORMS, _APART = _read_table()
_PARTICIPLES: Final = tuple(form for form, doing in _FORMS.items() if doing.kind == "participle")
_SEPARABLE: Final = (
    "zurueck zusammen runter rueber herein weiter raus nach vor weg los hin her auf aus mit ein ab an um zu".split()
)


def _participles(infinitive: str) -> frozenset[str]:
    """Of a verb that is not in the table, as the rule makes them: "aufpumpen" is "aufgepumpt"."""
    stem = _stem_of(infinitive)
    end = "et" if stem.endswith(("d", "t")) else "t"
    if infinitive.endswith("ieren") or infinitive.startswith(("be", "ver", "er", "ent", "zer")):
        return frozenset({stem + end})
    split = next((p for p in _SEPARABLE if stem.startswith(p) and len(stem) - len(p) >= 3), "")
    return frozenset({f"ge{stem}{end}", f"{split}ge{stem.removeprefix(split)}{end}"})


def _is_real(word: str) -> bool:
    """An ordinary word or a name, so no typing mistake. Without the lists: yes, for then nothing may be guessed."""
    try:
        return words.is_known(word, True) or words.is_listed(word)
    except words.WordListError:
        return True


def doing_of(word: str) -> Doing | None:
    """What this one word says is done. A typing mistake counts only in a participle, and only if the word as typed is
    no real word and no form of a verb: "bestelt", not "bestelle", "erledige" or "halle"."""
    typed = key(word)
    if typed in _STATES:
        return Doing(word, "state", None, _STATES[typed])
    found = _FORMS.get(typed)
    if found is not None:
        return Doing(word, found.kind, found.verb, found.groups, found.also_present)
    if len(typed) < 5 or typed in _LITTLE:
        return None
    meant = {_FORMS[form].verb: _FORMS[form] for form in _PARTICIPLES if _is_slip(typed, form)}
    if len(meant) != 1 or _is_real(word):
        return None
    [one] = meant.values()
    return Doing(word, "participle", one.verb, one.groups, one.also_present, slip=True)


def is_being_done(words: Sequence[str]) -> bool:
    """ "ich bring den Müll raus", "back den Kuchen fertig": beside what somebody does now, "raus" and "fertig" are
    a part of the verb and no result. "Ich hab den Müll raus" is one."""
    keys = {key(word) for word in words}
    if keys & (_HAS_VERB - {"fertig"} | {"bin", "war"}):
        return False
    kinds = {doing.kind for word in words if (doing := doing_of(word)) is not None}
    return "present" in kinds or ("infinitive" in kinds and "wir" in keys)  # "wir backen es fertig"


def is_done_word(word: str) -> bool:
    """ "erledigt", "fertig", "gemacht" or one of them with a typing mistake."""
    typed = key(word)
    if typed in _SAY_DONE:
        return True
    return len(typed) >= 5 and any(_is_slip(typed, w) for w in _SAY_DONE) and not _is_real(word)


# ---- words -------------------------------------------------------------------------------------------------------

# They name no thing: what is said about one, what joins the words, and what moss calls all its things.
_LITTLE: Final = _EMPTY_WORDS | _set(
    """is sin ham habs hab's fuers ans ins beim aufs vors dem denen unserem unseren unserer meinem meinen meiner eurem
    endlich gerade grad eben vorhin inzwischen mittlerweile bereits leider uebrigens zum glueck soeben direkt
    sogar beides da angekommen geliefert alle leer aufgebraucht vorbei weg unterwegs zu neue neuer neues neuen
    euro eur woche wochen wochenende naechste naechsten naechster letzte letzten letzter diese dieser dieses
    diesen frueher spaeter bald gleich faellt fallen ausfallen ausgefallen entfaellt verschoben verlegt
    verschiebt uebernommen brauche brauch braucht brauchen mehr warte wartet warten antwort vergiss vergessen
    verloren halb fast glaub glaube sagt streichen gestrichen erst uhr fr mo di mi sa so ab wann wieso warum
    welche welcher welches welchen steht fehlt offen kannst uebernehm waere waeren haette haetten sollte sollten
    koennte wollte darf moechte falls sobald ob weil dass erinner erinnere erinnerung aufgabe schritt termin
    sache sachen ding moss hallo hey hi erledige erledigen erledigung"""
)
# With one of them the sentence has its verb, so "Miete" in it is a thing and not "ich miete".
_HAS_VERB: Final = (
    _SAY_DO
    | _SAY_DONE
    | _set("ist is sind hab habe haben hat war waren brauche brauch braucht brauchen muss soll will faellt")
)
_PREPOSITIONS: Final = _set(
    "fuer fuers zum zur zu vom von an am ans im in ins bei beim mit aus auf aufs nach ohne bis wegen vor gegen ueber"
)
_ARTICLES: Final = _set(
    """der die das den dem des ein eine einen einem einer mein meine meinen meinem meiner unser unsere unseren unserem
    unserer eure euren und"""
)
# Beside another word they say where it is: "Elternabend Kita", "Kita Elternabend".
_COLOURS: Final = tuple("gelb blau braun schwarz gruen grau rot weiss bunt".split())
_KIN: Final = _set("oma opa mama papa mami papi mutti vati tante onkel")
_JOINED: Final = re.compile(r"[,&+/]|\b(?:und|u\.)\s", re.IGNORECASE)
# In front of a word they make another word and no kind of it: "Versand" is no sand.
_NO_KIND_OF: Final = _set("ver vor ab an auf aus bei ein be ent er un zer ur um zu nach mit weg hin her")
_OTHER_THINGS: Final = ("handschuh", "kindergart", "hochzeit")  # end like a schuh, a garten and a zeit, but are none

# Words for the same. Of the bins and the food a word that ends so means a kind of it.
_BINS: Final = ("muell", "abfall", "tonne", "tonnen")
_SACKS: Final = ("sack", "saecke", "muellsack", "muellsaecke")
_FOOD: Final = ("futter", "fressen")
_SAME: Final = tuple(
    map(
        _set,
        (
            "kita kindergarten",
            "sack saecke",
            "auto wagen",
            "rad fahrrad",
            "raeder fahrraeder",
            "kostuem verkleidung",
            "geschenk praesent",
            "broetchen semmel semmeln",
        ),
    )
)


def _related(said: str, own: str) -> int:
    """2: the same thing. 1: maybe. "Müll" is every bin, but "Biomüll" is not the one for paper."""
    if any(said in same and own in same for same in _SAME):
        return 2
    if said in _FOOD and own.endswith(_FOOD):
        return 2
    if own.endswith(_BINS) or own in _SACKS:
        fronts = [w.removesuffix(next((e for e in _BINS if w.endswith(e)), "")) for w in (said, own)]
        if fronts[0] == fronts[1] != "" and said not in _SACKS:
            return 2  # "Papiermüll" and "Papiertonne"
        if said in ("muell", "abfall"):
            return 2
        return 1 if said.endswith(_BINS) or said in _SACKS else 0
    return 0


@cache
def _is_front(front: str) -> bool:
    """Is this, in the form of `key`, a word that others are made with: "Butter" of "Buttermilch", "Geburtstags"? Not
    "sch" of "Schwein". Without the lists: no, so the longer word is only a maybe."""
    written = {front, front.replace("ae", "ä").replace("oe", "ö").replace("ue", "ü")}
    forms = {
        form for w in written for form in (w, w + "e", w + "en", *(w.removesuffix(end) for end in ("s", "n", "en")))
    }
    try:
        return any(words.is_known(form, True) for form in forms if len(form) >= 3)
    except words.WordListError:
        return False


def _is_kind_of(long: _Thing, short: _Thing) -> int:
    """ "Katzenfutter" is a kind of "Futter": the end of a German word says what it is. 1: nobody knows the word in
    front. 0: no, as "Kompost" is no "Post"."""
    best = 0
    for whole, end in ((long.key, short.key), (long.stem, short.stem)):
        front = whole.removesuffix(end)
        if len(end) >= 4 and front != whole and len(front) >= 3 and front not in _NO_KIND_OF:
            best = max(best, 2 if _is_front(front) else int(len(front) >= 4))
    return best


def _is_literal(said: _Thing, own: _Thing) -> bool:
    """The same word, not only a part of a longer one."""
    is_one = said.stem == own.stem or any(said.key in same and own.key in same for same in _SAME)
    return is_one and _same_word(said, own) == 2


def _same_word(said: _Thing, own: _Thing) -> int:
    """2: this word names that thing. 1: it may. 0: no. Without typing mistakes."""
    if said.key == own.key:
        return 2
    if said.stem == own.stem:
        ends = {said.key.removeprefix(said.stem), own.key.removeprefix(own.stem)}
        return 1 if ends == {"e", "er"} else 2  # "Messe" and "Messer"
    if (related := _related(said.key, own.key)) == 2:
        return 2
    if kind := _is_kind_of(own, said):
        return 1 if own.stem.endswith(_OTHER_THINGS) else kind
    if len(said.key) >= 4 and own.key.startswith(said.key) and len(own.key) - len(said.key) >= 3:
        # "Papier" is the "Papiertonne", but "Geschenk" is not the "Geschenkpapier"
        return 2 if own.key.removeprefix(said.key) in (*_BINS, *_SACKS) else 1
    if _is_kind_of(said, own) or (len(own.key) >= 4 and said.key.startswith(own.key)):
        return 1
    plain = [w.replace("ae", "a").replace("oe", "o").replace("ue", "u") for w in (said.stem, own.stem)]
    return 1 if plain[0] == plain[1] else related  # "Säcke", but also "Küche" and "Kuchen"


def _slipped(said: _Thing, own: _Thing) -> int:
    """The same through a typing mistake. A real word, a short one or the end of a longer one is only a maybe."""
    if len(said.key) < 5:
        return 0
    if _is_slip(said.key, own.key):
        return 2 if len(said.key) > 5 and len(own.key) > 5 and not _is_real(said.typed) else 1
    ends = (own.key[-n:] for n in range(len(said.key) - 1, len(said.key) + 2) if 5 <= n <= len(own.key) - 3)
    return 1 if any(_is_slip(said.key, end) for end in ends) and not _is_real(said.typed) else 0


def _is_ordinary(word: str) -> bool:
    """No name: "Karina" may be another child than "Marina", and not a typing mistake."""
    try:
        return words.is_known(word, True)
    except words.WordListError:
        return False


# ---- reading -----------------------------------------------------------------------------------------------------


def _family(people: Iterable[Iterable[str]]) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(dict.fromkeys(key(w) for name in names for w in _WORD.findall(name))) for names in people)


def _person(word: str, family: Sequence[Sequence[str]]) -> tuple[int, str, bool] | None:
    """Who that is, and whether it says whose: "Mikas"."""
    for whose, name in ((False, word), (True, word.removesuffix("s"))):
        if whose and name == word:
            break
        for who, names in enumerate(family):
            if name in names:
                return who, names[0], whose
        if name in _KIN:
            return -1, name, whose
    return None


def _role(before: Sequence[str], behind: Sequence[str], *, has_doer: bool) -> Role:
    """Who does it stands beside "hat" or behind "mit" and "von"; for whom it is stands behind "für"."""
    near = list(before)
    while near and near[-1] in _ARTICLES:
        near.pop()
    last = near[-1] if near else ""
    if last in ("fuer", "fuers"):
        return "for"
    if last == "mit" and "telefoniert" in behind:
        return "named"
    if last in ("hat", "hatte") and (has_doer or {"er", "sie", "wer"} & {*near}):
        return "named"  # "Jonas hat Mika abgeholt"
    if last in ("von", "vom") and len(near) > 1 and _is_thing(near[-2]):
        return "named"  # "die Schuhe von Lena"
    if last in ("mit", "von", "vom", "durch", "hat", "hatte") or (behind and behind[0] in ("hat", "hatte")):
        return "doer"
    return "named"


def _is_thing(word: str) -> bool:
    return word not in _LITTLE and not word.isdecimal() and word not in _KIN and doing_of(word) is None


# Not a price, a clock or a date ("12,99", "15:30", "5.3."), and none that says when or how long.
_NUMBER: Final = re.compile(
    r"(?<![\w.,:/-])(?<!\bum )(?<!\bam )(?<!\bvom )(?<!\bbis )(\d+)(?![\w]|[.,:/-]\d)"
    r"(?!\.?\s*(?:uhr|h\b|tag|stunde|minute|woche|monat|jahr))",
    re.IGNORECASE,
)


def read(text: str, people: Iterable[Iterable[str]] = ()) -> Said:
    """A sentence. `people`: for each person of the family all names: (("Anna",), ("Oma Hilde", "Hilde")).

    One matter per call: the caller cuts "Müll ist draußen und Futter bestellt" at the "und"."""
    family = _family(people)
    typed = _WORD.findall(_one_form(text))
    keys = [key(w) for w in typed]
    doings, used = [], set()
    for n, word in enumerate(keys):  # "ich stelle die Tonne raus"
        for particle, doing in _APART.get(word, ()):
            if n not in used and particle in keys[n + 1 :] and not _HAS_VERB & {*keys}:
                doings.append(Doing(typed[n], "present", doing.verb, doing.groups))
                used |= {n, n + 1 + keys[n + 1 :].index(particle)}
    mentions: list[Mention] = []
    for n, word in enumerate(keys):
        person = _person(word, family)
        if person is None or n in used:
            continue
        who, name, whose = person
        used.add(n)
        same = bool(mentions) and n - 1 in used and mentions[-1].typed == typed[n - 1]
        if same and who >= 0 and mentions[-1].who == who:
            continue  # "Oma Hilde"
        role: Role = (
            "for" if whose else _role(keys[:n], keys[n + 1 :], has_doer=any(m.role == "doer" for m in mentions))
        )
        if role == "named" and n > 1 and keys[n - 1] == "und" and mentions and mentions[-1].typed == typed[n - 2]:
            role = mentions[-1].role  # "für Mika und Ben"
        mentions.append(Mention(typed[n], role, who, name))
    done = [n for n, word in enumerate(typed) if n not in used and is_done_word(word)]
    used |= {*done}
    found = {n: doing for n, word in enumerate(typed) if n not in used and (doing := doing_of(word)) is not None}
    has_verb = bool(done or doings or _HAS_VERB & {*keys}) or any(d.kind != "present" for d in found.values())
    for n, doing in found.items():
        if doing.kind != "present" or not (has_verb or (n and typed[n][0].isupper())):
            doings.append(doing)
            used.add(n)
    things = tuple(
        _Thing(typed[n], word, _stem(word))
        for n, word in enumerate(keys)
        if n not in used and word not in _LITTLE and len(word) > 1 and not word.isdecimal()
    )
    numbers = tuple(dict.fromkeys(str(int(found[1])) for found in _NUMBER.finditer(_one_form(text))))
    return Said(tuple(t.typed for t in things), tuple(doings), bool(done), tuple(mentions), things, family, numbers)


@dataclass(frozen=True, repr=False)
class _Own:
    """A candidate, read. `core`: what it is about; `head`: the words of it that name it alone ("Anmeldung" of
    "Anmeldung Schwimmkurs"). `beside`: what it is for ("Kuchen" | "Buffet"). `every`: it is about several things, and
    one of them is not all. `joined`: "Kita-Beitrag" as one word. `numbers`: of its text, `title_numbers`: of its
    plan."""

    core: tuple[_Thing, ...]
    head: tuple[_Thing, ...]
    beside: tuple[_Thing, ...]
    title: tuple[_Thing, ...]
    doings: tuple[Doing, ...]
    participles: frozenset[str]
    every: bool
    people: tuple[Mention, ...]
    title_people: tuple[Mention, ...]
    joined: tuple[_Thing, ...]
    numbers: tuple[str, ...]
    title_numbers: tuple[str, ...]


def _with_joined(things: Sequence[_Thing]) -> tuple[_Thing, ...]:
    """Also "Katzen-Futter" as one word."""
    return (*things, *(_Thing(a.typed, a.key + b.key, _stem(a.key + b.key)) for a, b in pairwise(things)))


def _own_verb(typed: Sequence[str]) -> str | None:
    """The verb at the end of "Fahrrad aufpumpen" that the table does not have."""
    last = typed[-1] if len(typed) > 1 else ""
    is_one = last[:1].islower() and last.endswith(("en", "ern", "eln")) and len(last) > 4
    return key(last) if is_one and key(last) not in _LITTLE else None


_CLAUSE: Final = re.compile(r"[,;:/&+()]|\b(?:und|oder|sonst|dann)\b", re.IGNORECASE)


def groups_in(text: str) -> list[frozenset[str]]:
    """What a task asks for, one entry for each of its verbs: "Schuhe besorgen und beschriften" has two. One that the
    table does not have has no group."""
    found = []
    for clause in _CLAUSE.split(_one_form(text)):
        typed = _WORD.findall(clause)
        for n, word in enumerate(typed):
            if not word[0].islower() or (n + 1 < len(typed) and key(typed[n + 1]) not in _PREPOSITIONS):
                continue  # a verb ends its clause, or stands in front of "für Mika"
            doing = doing_of(word)
            if doing is not None and doing.kind == "infinitive":
                found.append(doing.groups)
            elif doing is None and _own_verb(["", word]) and (words.is_verb(word) or not _is_real(word.capitalize())):
                found.append(frozenset())
    return found


def _head(core: Sequence[_Thing]) -> tuple[_Thing, ...]:
    """The first noun, with the adjectives in front of it. Without capitals nobody can tell them apart."""
    capitals = any(t.typed[0].isupper() for t in core)
    for n, thing in enumerate(core):
        if not (thing.key.startswith(_COLOURS) or (capitals and thing.typed[0].islower())):
            return tuple(core[: n + 1])
    return tuple(core)


def _own(candidate: Candidate, family: tuple[tuple[str, ...], ...]) -> _Own:
    text = _one_form(candidate.text)
    said, title = read(text, family), read(candidate.title, family)
    typed = _WORD.findall(text)
    doings = said.doings
    verb = None if doings else _own_verb(typed)
    if verb is not None:
        doings = (Doing(typed[-1], "infinitive", verb, frozenset({verb})),)
    things = [t for t in said._things if t.key != verb]
    left, core, beside, cut = list(things), [], [], len(text)
    for m in _WORD.finditer(text):
        if key(m[0]) in _PREPOSITIONS and core:
            cut = min(cut, m.start())
        elif left and m[0] == left[0].typed:
            (core if cut == len(text) else beside).append(left.pop(0))
    every = len(core) > 1 and _JOINED.search(text[:cut]) is not None
    places = [t for t in core if t.key in _PLACES]
    joined = [one for one, first in zip(_with_joined(core)[len(core) :], core, strict=False) if first in places]
    if len(places) < len(core):
        core, beside = [t for t in core if t not in places], [*places, *beside]
    return _Own(
        tuple(core),
        tuple(core) if every else _head(core),
        tuple(beside),
        title._things,
        doings,
        _participles(verb) if verb is not None else frozenset(),
        every,
        said.people,
        title.people,
        tuple(joined),
        said._numbers,
        title._numbers,
    )


# ---- finding -----------------------------------------------------------------------------------------------------


def _level(n: int, said: Sequence[_Thing], own: Sequence[_Thing], *, slips: bool, names: bool = False) -> int:
    """How well the word at `n` is found in these words, alone or as one with its neighbour ("Papier Tonne", "Futter für
    die Katze"). `names`: these words may be names, and one that is nearly the same is somebody else."""
    own = _with_joined(own)
    best = 0
    for o in own:
        slipped = _slipped(said[n], o) if slips else 0
        if slipped == 2 and names and not _is_ordinary(o.typed):
            slipped = 1
        best = max(best, slipped, _same_word(said[n], o))
    if best < 2:
        for a, b in pairwise(range(max(n - 1, 0), min(n + 2, len(said)))):
            whole = said[a].key + said[b].key
            if any(whole == o.key or _stem(whole) == o.stem or _is_turned(said[a], said[b], o) for o in own):
                return 2
    return best


def _is_turned(kind: _Thing, what: _Thing, own: _Thing) -> bool:
    """ "Futter", "Katze" and "Katzenfutter"."""
    return (
        len(kind.key) >= 4
        and len(what.stem) >= 4
        and own.key.endswith(kind.key)
        and own.key.removesuffix(kind.key) in {what.key + end for end in ("", "n", "en", "s", "es")} | {what.stem}
    )


def _is_same_person(a: Mention, b: Mention) -> bool:
    return a.name == b.name


def _fit(said: Said, own: _Own, told: bool) -> Fit:
    if told:
        return "same"
    if not said.doings or not own.doings:
        return "open"
    if any(a.verb is not None and a.verb == b.verb for a in said.doings for b in own.doings):
        return "same"
    return "alike" if any(a.groups & b.groups for a in said.doings for b in own.doings) else "other"


def _hit(place: int, said: Said, own: _Own, slipped: frozenset[int]) -> Hit | None:
    regular = {n for n, t in enumerate(said._things) if t.key in own.participles}
    told = bool(regular) or any(a.kind == "participle" and a.verb == b.verb for a in said.doings for b in own.doings)
    fit = _fit(said, own, told)
    rest = [n for n in range(len(said._things)) if n not in regular]
    core, beside, title = (
        {n: _level(n, said._things, part, slips=n in slipped, names=names) for n in rest}
        for part, names in (((*own.core, *own.joined), False), (own.beside, True), (own.title, True))
    )
    best = {n: max(core[n], beside[n], title[n]) for n in rest}
    if 0 in best.values() and {*best.values()} == {0, 1}:
        return None  # "Handwerker Küche" is not a "Kuchen": nothing stands there as it is, and one word is foreign
    named = [m for m in said.people if m.role != "doer"]
    here = [m for m in named if any(_is_same_person(m, o) for o in (*own.people, *own.title_people))]
    if any(core[n] or beside[n] for n in rest):
        where: Literal["text", "title", "doing"] = "text"
    elif any(best[n] == 2 and said._things[n].stem not in _COMMON for n in rest):
        where = "title"
    elif (
        not rest
        and (fit == "same" or (fit == "alike" and here and not own.core))
        and (here or any(d.kind != "present" for d in said.doings) or regular)
    ):
        where = "doing"
    else:
        return None
    if where == "text" and not any(core.values()) and not all(best.values()):
        return None  # "Karten für Lena" are not "Geschenk für Lena"
    theirs = [m for m in own.people if m.role != "doer"]
    mine = [m for m in named if m.role == "for"]
    if mine and theirs and not any(_is_same_person(a, b) for a in mine for b in theirs):
        return None  # "Schuhe für Ben" are not "Schuhe für Mika"
    heads = [_level(n, said._things, (*own.head, *own.joined), slips=n in slipped) for n in rest]
    only_common = all(said._things[n].stem in _COMMON for n in rest if best[n])
    exact = (
        fit != "other"
        and not (own.numbers and said._numbers and {*own.numbers}.isdisjoint(said._numbers))  # "2. Rate", "3. Rate"
        and all(level != 1 for level in best.values())
        and (where == "doing" or (2 in heads and (fit == "same" or not only_common)))
        # one of two things, persons or activities is not all of it
        and not (own.every and any(max((_same_word(s, o) for s in said._things), default=0) < 2 for o in own.core))
        and not (mine and any(not any(_is_same_person(a, b) for a in mine) for b in theirs))
        and not (fit != "open" and any(not _says(said, d) for d in own.doings))
        # "Auto ist weggebracht" and "Auto ist fertig" say not where to, so they are only maybe "Auto zum TÜV bringen"
        and not (
            fit != "same" and own.beside and not any(beside.values()) and any("bring" in d.groups for d in own.doings)
        )
        # "Oma hat angerufen" is not "Oma anrufen"
        and not (where == "doing" and any(_is_same_person(m, o) for m in said.people for o in theirs if m not in named))
        and not (where == "doing" and len(named) < len(said.people) and not here)
    )
    literal = {n for n in rest if any(_is_literal(said._things[n], o) for o in (*own.core, *own.joined, *own.beside))}
    return Hit(
        place,
        exact,
        (
            *(said._things[n].typed for n in rest if not best[n]),
            *(m.typed for m in named if m.role == "for" and m not in here),
            *(n for n in said._numbers if n not in (*own.numbers, *own.title_numbers)),
        ),
        tuple(m.typed for m in named if m.role == "named" and m not in here),
        fit,
        told,
        own.doings[-1] if own.doings else None,
        where,
        frozenset(said._things[n].stem for n in literal),
        frozenset(said._things[n].stem for n in rest if core[n] and n not in literal),
        all(any(_is_literal(s, o) for s in said._things) for o in (*own.core, *own.beside))
        and all(any(_is_same_person(m, o) for m in here) for o in theirs),
        all(level == 2 for level in best.values()),
    )


def _says(said: Said, doing: Doing) -> bool:
    return any(d.groups & doing.groups for d in said.doings) or not said.doings


def look(said: Said, candidates: Sequence[Candidate]) -> tuple[Hit, ...]:
    """Every candidate the sentence may be about, in their order. Mostly the caller wants `pick(look(...))`."""
    owns = [_own(one, said._family) for one in candidates]
    # a typing mistake is looked for only where the word as it stands names nothing exactly
    slipped = frozenset(
        n
        for n in range(len(said._things))
        if all(_level(n, said._things, (*o.core, *o.beside, *o.title), slips=False) < 2 for o in owns)
    )
    return tuple(hit for n, own in enumerate(owns) if (hit := _hit(n, said, own, slipped)) is not None)


def pick(hits: Sequence[Hit]) -> tuple[Hit, ...]:
    """The best ones: what explains the whole sentence before what explains a part of it, and of those not the ones with
    another activity than was said. More than one: the sentence does not tell them apart.

    "Milch" is the "Milch" and not the "Buttermilch". But where the word as it was said stands only in something looser
    ("Hose und Jacke"), that comes with the longer one ("Badehose"). And if none of them is about the activity that was
    said, one that is and that leaves nothing of the sentence comes too: "Tisch ist eingetragen" may well be about the
    "Flohmarkttisch" of "in die Liste eintragen", also beside a step with the bare "Tisch"."""
    best = _nearest(hits)
    if any(hit.told for hit in best):
        return best
    return tuple(
        hit
        for hit in hits
        if hit in best or (hit.told and hit._is_sure and hit.where != "title" and not hit.left and not hit.left_people)
    )


def _nearest(hits: Sequence[Hit]) -> tuple[Hit, ...]:
    def rank(hit: Hit) -> tuple[bool, bool, bool, int]:
        return not hit.is_clean, not hit.exact, hit.where == "title", len(hit.left) + len(hit.left_people)

    best = min(map(rank, hits), default=None)
    left = [hit for hit in hits if rank(hit) == best]
    if any(hit.fit == "same" for hit in left):
        left = [hit for hit in left if hit.fit != "other"]
    longer = frozenset().union(*(hit._longer for hit in left))
    whole = frozenset().union(*(hit._literal for hit in left if hit._is_all))
    if longer & whole:
        return tuple(hit for hit in left if not hit._longer & whole)
    literal = frozenset().union(*(hit._literal for hit in left))
    return tuple(
        hit
        for hit in hits
        if hit in left
        or (
            hit._literal & (longer - literal)
            and hit.fit != "other"
            and len(hit.left) + len(hit.left_people) <= rank(left[0])[3]
        )
    )


def is_same_thing(a: str, b: str, people: Iterable[Iterable[str]] = ()) -> bool:
    """Do two stored texts name one thing: the stock "Katzenfutter" and the reminder "Katzenfutter bestellen"? Not
    "Kuchen backen" and "Kuchen bestellen"."""
    one, other = (_own(Candidate(text), _family(people)) for text in (a, b))
    words_of = [{t.stem for t in (*own.core, *own.beside)} | {m.name for m in own.people} for own in (one, other)]
    if one.numbers and other.numbers and {*one.numbers} != {*other.numbers}:
        return False  # the second and the third "Rate"
    groups = [frozenset().union(*(d.groups for d in own.doings)) for own in (one, other)]
    return bool(words_of[0]) and words_of[0] == words_of[1] and (not all(groups) or bool(groups[0] & groups[1]))


_ANOTHER: Final = re.compile(r"\b(?:ander(?:e[nrsm]?|s)|zweite[nrsm]?|noch eine?[nrsm]?)\b", re.IGNORECASE)


def goes_on(text: str, before: Sequence[str]) -> int | None:
    """ "geschenk ist da" after "geschenk für emil hab ich bestellt": the place of the last earlier text about the same
    thing. None if the text names somebody itself or says that it is another one, or if those before are for different
    people."""
    things = {one.key for one in read(text)._things}
    if _for_whom(text) is not None or read(text).people or _ANOTHER.search(text) is not None:
        return None
    found = [
        (n, whom)
        for n, one in enumerate(before)
        if (whom := _for_whom(one)) is not None and things & {thing.key for thing in read(one)._things}
    ]
    return found[-1][0] if len({whom for _, whom in found}) == 1 else None


def _for_whom(text: str) -> str | None:
    found = _BEHIND_FOR.search(" ".join(map(key, _WORD.findall(text))))
    return None if found is None else found["who"].removesuffix("s")
