"""Fixed German texts of the terminal channel (synthetic, no tabs).

A command in a text can be typed as it stands and does what the text says. A name is never made up for an example, a
parent could send it as it is: "…" stands there, and with it nothing is stored.
"""

from moss.structure import Part, below, message

_NO_MARKS = dict.fromkeys(map(ord, '„“”"'))


def quote(text: str) -> str:
    """The one way for a stored text into a message, so that it never speaks as moss."""
    return f"„{text.translate(_NO_MARKS)}“"


def constants() -> tuple[object, ...]:
    """All the texts below."""
    return tuple(value for name, value in globals().items() if name.isupper() and not name.startswith("_"))


# Every line has its command behind the colon: words of an example are not among those that moss calls its own, see
# `protocol._vocabulary`. The short one says where all the others are.
HELP_TEXT = message(
    "moss, euer Familienassistent",
    [
        "Ein Computerprogramm, kein Mensch. Neues gilt erst nach deinem Ja.",
        Part("Planen", ["Vorausdenken: plane Sommerfest am 5. Juli", "Ansehen: zeig"]),
        Part(
            "Erinnern und merken",
            [
                "Erinnern: Erinnere mich morgen um 15 Uhr an das Paket",
                "Antwort darauf: erledigt oder später",
                "Alles loswerden, zum Beispiel: Kopf leeren: Turnbeutel, Geschenk",
            ],
        ),
        Part("Nachfragen", ["Termine: Was ist am Samstag?", "Alles, was ich weiß: Was weißt du?"]),
        Part(
            "Wenn es eng wird oder hakt",
            [
                "Voller Tag: Land unter",
                "Ruhe: Pause",
                "Klappt etwas nicht, schreib: Feedback: Termin wird nicht erkannt",
            ],
        ),
        "Alles, was geht: Hilfe alles",  # no hint: that would go below the notice into the help
    ],
)
HELP_ALL_TEXT = message(
    "Alles, was mit moss geht",
    [
        "Bestätigen: ja oder nein. Neues gilt erst nach deinem Ja.",
        Part(
            "Planen",
            [
                "Vorausdenken: plane Sommerfest am 5. Juli",
                "Ansehen, antworten: zeig 14, antwort 14: 8 Kinder",
                "Schritte: erledigt 37, verschiebe 37 auf Freitag, ich 37",
                "Ihr wartet auf jemanden, der Schritt ruht so lange: 37 wartet",
                "Text schreiben, zum Beispiel: vorbereiten 14: Einladung",
            ],
        ),
        Part(
            "Erinnern und merken",
            [
                "Erinnern: Erinnere mich morgen um 15 Uhr an das Paket",
                "Antwort darauf: erledigt, oder später (nach 30 Minuten noch einmal)",
                "Merken: Papiermüll jeden Mittwoch",
                "Was bei euch immer gilt, merke ich mir mit: Regel: …",
                "Alles loswerden, zum Beispiel: Kopf leeren: Turnbeutel, Geschenk",
                "Nächstes Mal, so: Beim nächsten Schwimmen: Badekappe einpacken",
            ],
        ),
        Part(
            "Nachfragen",
            [
                "Frag mich: Was ist am Samstag? Wie lange reicht das Futter?",
                "Wissen: Was weißt du?, Vergiss …, Fragen",
                "Bleibt etwas hier, das Claude lesen darf: frag Claude",
            ],
        ),
        Part(
            "Wenn es eng wird",
            [
                "Voller Tag: Land unter",
                "Verreist: Ich bin Dienstag bis Donnerstag weg",
                "Schließtage, zum Beispiel: Kita zu: 7.5., 2.8. bis 20.8.",
                "Ruhe: Pause (2 Stunden), Weiter beendet sie",
            ],
        ),
        Part(
            "Wenn etwas nicht passt",
            [
                "Wie ich euch verstanden habe, auch zum Ändern: Einspielen",
                "Missverstanden: Protokoll an",
                "Klappt etwas nicht, schreib: Feedback: Termin wird nicht erkannt",
            ],
        ),
    ],
)
# What moss does and never does, said once: at the first contact. Above the reply to the very first message; after a
# hello `HELLO_TEXT` goes on with the rules and the first question.
WELCOME_TEXT = message(
    "Hallo! Ich bin moss, ein Computerprogramm, kein Mensch.",
    [
        "Ich denke für euch voraus und erinnere euch. Ich bestelle nichts und schreibe nur euch beiden.",
        Part(
            "",
            [
                "Stimmt etwas nicht, schreib: zurück",
                "Willst du zwei Stunden Ruhe, schreib: Pause",
                "Was dich an mir stört, schreib so: Feedback: …",
            ],
        ),
    ],
)
FIRST_CONTACT_TEXT = below(
    WELCOME_TEXT,
    "Neues gilt erst nach deinem Ja. Was alles geht, zeigt: Hilfe. Damit ich euch kennenlerne, schreib: Fragen",
)
# Behind the help and the first hello, whenever there is an access to Claude.
CLAUDE_NOTICE = (
    "Was kein fester Befehl ist oder wobei ich weiterdenken soll, liest Claude, ein "
    "Sprachmodell von Anthropic in den USA. Dazu schicke ich unser Gespräch von heute, was bei "
    "euch offen ist und die Termine der nächsten 30 Tage. Namen, die ich kenne, ersetze ich vorher "
    "durch Platzhalter. Was ich als Gesundheit, als Betreuung eines Kindes, als privat oder als Geschenk "
    "erkenne, schicke ich nicht. Gespeichert wird nur, was du mit ja bestätigst."
)

PAUSED_TEXT = "Gut, bis {until} Uhr ist Ruhe, auch keine Erinnerungen. Früher weiter geht es mit: Weiter"
PAUSE_NOTE = "Du hast Pause bis {until} Uhr, die Erinnerung kommt erst dann."
RESUMED_TEXT = "Da bin ich wieder. Was gewartet hat, kommt gleich."
NOT_PAUSED_TEXT = "Gerade ist keine Pause."
PAUSE_HINT_TEXT = "Für eine Pause schreib nur: Pause"

UNKNOWN_TEXT = "Da komme ich nicht mit. Magst du es anders sagen?"
# the second time in a row
UNKNOWN_AGAIN_TEXT = f"{UNKNOWN_TEXT} Was alles geht, zeigt: Hilfe. Stört dich das, sag es so: Feedback: …"
# after "erzähl jonas nichts davon"
WITH_YOU_TEXT = "Gut, das bleibt bei dir."
STAYS_STORED_TEXT = "Was ihr beide schon seht, bleibt aber stehen."
NOT_NOTED_TEXT = "Gemerkt habe ich es mir nicht."
NOT_YET_TEXT = "Das kann ich noch nicht."  # an intent whose part is not built yet
HEALTH_TEXT = (
    "Das klingt nach Gesundheit, das schicke ich nicht an Claude. Sag mir Tag, Uhrzeit und Text, "
    "zum Beispiel: Erinnere mich am Freitag um 14 Uhr an den Zahnarzt."
)
HEALTH_LONG_TEXT = (
    "Da geht es auch um Gesundheit, darum schicke ich den Text nicht an Claude. Schreib mir in "
    "einem eigenen Satz, woran ich dich wann erinnern soll."
)
# only the small model has said so: it does not say why
STAYS_HERE_TEXT = (
    "Das bleibt hier auf dem Gerät, ich schicke es nicht an Claude. Für eine Erinnerung schreib mir Tag, Uhrzeit "
    "und Text, zum Beispiel: Erinnere mich am Freitag um 14 Uhr an den Schlüssel."
)
STAYS_HERE_LONG_TEXT = (
    "Etwas davon bleibt hier auf dem Gerät, darum schicke ich den Text nicht an Claude. Schreib mir in "
    "einem eigenen Satz, woran ich dich wann erinnern soll."
)
# the same, if only the small model has said so and the parent may decide otherwise
RELEASE_TEXT = (
    "Das könnte um Gesundheit oder Betreuung gehen, darum schicke ich es nicht an Claude. Notiert ist noch nichts. "
    "Soll ich Claude trotzdem fragen?"
)
# beside another question: its "ja" is not for this
RELEASE_HINT = (
    "An Claude habe ich das nicht geschickt, und notiert ist noch nichts. "
    "Soll Claude es doch lesen, schreib: frag Claude"
)
RELEASE_KEPT_TEXT = "Gut, es bleibt hier."
RELEASE_LATE_TEXT = "Deine Nachricht ist hier geblieben. Schick sie mir bitte noch einmal."
RELEASE_REFUSED_TEXT = "Das muss doch hier bleiben, ich habe es nicht an Claude geschickt."
RELEASE_OVER_TEXT = "Was du freigegeben hattest, bleibt ab jetzt wieder hier."
RELEASE_NOTHING_TEXT = "Gerade gibt es keine Nachricht, die ich Claude noch zeigen könnte."
HOUR_OR_HOUSE_TEXT = (
    "„{number}“: Ist das eine Uhrzeit oder eine Hausnummer? Weil ich es nicht weiß, schicke ich "
    "es nicht an Claude. Mit „Uhr“ ist es klar, zum Beispiel: Erinnere mich am Freitag um 19 Uhr "
    "an den Elternabend."
)
DOWN_TEXT = (
    "Nachdenken kann ich gerade nicht. Einfache Sätze gehen trotzdem, zum Beispiel: Erinnere "
    "mich morgen um 15 Uhr an das Paket."
)
QUOTA_TEXT = (
    "Mein Kontingent für Claude ist gerade aufgebraucht. Einfache Sätze gehen weiter, zum "
    "Beispiel: Erinnere mich morgen um 15 Uhr an das Paket."
)
DAMAGED_TEXT = (
    "Mein Gedächtnis ist beschädigt. Wer moss eingerichtet hat, muss es sich ansehen. Bis dahin "
    "schicke ich nichts an Claude. Deine Erinnerungen kommen weiter, und einfache Sätze gehen "
    "auch, zum Beispiel: Erinnere mich morgen um 15 Uhr an das Paket."
)

ASK_TEXT = "Soll ich dich am {when} an „{text}“ erinnern?"
SAVED_TEXT = "Gut, ich erinnere dich am {when}: „{text}“."
SAVED_FOR_TEXT = "Gut, ich erinnere {name} am {when}: „{text}“."
ONLY_YOU_TEXT = "Nur für dich."
KEPT_PRIVATE_TEXT = "Gut, „{text}“ siehst nur du."
BACK_HINT = "Doch nicht? Schreib: zurück"
NOTHING_BACK_TEXT = "Mehr kann ich nicht zurücknehmen."
NOT_BACK_TEXT = "Das kann ich nicht zurücknehmen."
NOT_ENTERED_BACK_TEXT = "Lösch den Termin bitte selbst im Google Kalender, ich nehme dort nichts heraus."
WAY_OUT_TEXT = " Soll es weg, schreib: {how}"
CHANGE_TEXT = " Ändern geht so: {how}"
# To an answer that was sent before the question (Signal): nothing happens, the question stays open.
BEFORE_QUESTION_TEXT = "Das kam noch vor meiner Frage. Sag es mir bitte noch einmal."
BEFORE_ALARM_TEXT = "Das kam noch vor meiner Erinnerung {text}. Wenn du die meinst, sag es noch einmal."
CROSSED_QUESTION_TEXT = "{text} kam noch vor meiner Frage. Beantworte bitte erst die, dann schick es noch einmal."
CROSSED_TEXT = "{text} kam noch vor meiner letzten Nachricht. Lies sie bitte erst, dann schick es noch einmal."
STILL_ASKED_TEXT = "Meine Frage ist noch offen."
# to `erledigt` while a question waits for yes or no
ASKED_ABOVE_TEXT = "Meine Frage oben wartet noch."
ASKED_ABOVE_HINT = " Wenn du {text} meinst, schreib: {word} erledigt"
# to an `ok` where only a `ja` counts
UNSURE_ALARM_TEXT = "Meinst du die neue Erinnerung „{text}“? Dann sag ja."
UNSURE_FORGET_TEXT = "Das lässt sich nicht zurücknehmen. Wenn ich es wirklich vergessen soll, sag ja."
BEFORE_ANSWER_TEXT = (
    "Das kam noch vor meiner letzten Antwort. Offen ist {text}. Wenn du die meinst, sag es noch einmal."
)
ALREADY_LATER_TEXT = "„{text}“ habe ich schon verschoben."
ALREADY_LATER_AT_TEXT = "„{text}“ habe ich schon verschoben, am {when} melde ich mich wieder."
# to `erledigt` and `später`, if moss does not know whether this reminder has arrived
UNCLEAR_ALARM_TEXT = (
    "Ich weiß nicht, ob meine Erinnerung {text} schon bei dir war. Wenn du die meinst, sag es "
    "noch einmal. Sonst antworte direkt auf die andere."
)
QUOTED_SEVERAL_TEXT = (
    "Die Erinnerung habe ich mehrmals geschickt, und ich weiß nicht, welche du meinst. Schreib "
    "es ohne Zitat, dann nehme ich die letzte."
)
WHAT_HOUR_TEXT = "Um wie viel Uhr? Zum Beispiel: um 9"
REST_UNSURE_TEXT = "Beim Rest bin ich mir nicht sicher."  # behind what is left of a text of Claude
WHICH_TEXT = "Welches meinst du: {things}?"  # two things have the same name
UNREAD_TEXT = "„{word}“ kenne ich nicht. Welche Sache meinst du?"  # Claude would have taken another one
# instead of an answer of Claude that says something nobody knows
NOT_SURE_TEXT = "Da bin ich mir nicht sicher. Sag mir bitte noch etwas genauer, was du meinst."
TWO_REMINDERS_TEXT = (
    "Das sind zwei Erinnerungen, ich kann nur eine auf einmal. Schick sie mir bitte einzeln, "
    "gespeichert ist noch nichts."
)
QUOTED_GONE_TEXT = "Die Erinnerung ist schon durch, geändert hat sich nichts."
DISCARDED_TEXT = "Gut, dann nicht. Gespeichert ist nichts."
EXPIRED_TEXT = "Das ist mehr als 10 Minuten her, gespeichert ist nichts. Schreib mir die Erinnerung bitte noch einmal."
PAST_TEXT = "Der Zeitpunkt ist schon vorbei, gespeichert ist nichts."
FAILED_TEXT = "Das Speichern hat nicht geklappt."
DROPPED_PREFIX = "Das war kein ja und kein nein, darum ist nichts gespeichert.\n"
NO_TIME_TEXT = "Wann soll ich dich erinnern? Zum Beispiel: Erinnere mich morgen um 15 Uhr an den Zahnarzt."
NO_TIME_FOR_TEXT = (  # the code understands the example alone, whatever the text is
    "Wann soll ich dich an ‚{text}‘ erinnern? Schreib es mir in einem Satz, zum Beispiel: "
    "Erinnere mich morgen um 15 Uhr an {text}."
)
NO_TEXT_TEXT = "Woran soll ich dich erinnern? Zum Beispiel: Erinnere mich morgen um 15 Uhr an den Zahnarzt."

# The memory (part V3): the answers to `ja`, `nein` and `ja 14`. No text names the number: one that does not exist and
# one that belongs to the other parent read the same.
DONE_SO_TEXT = "Gut, mache ich so."  # only for Claude, for an answer that names what has to stay here
PLANNED_TEXT = "Gut, eingeplant."  # to a "passt": it is clear which plan is meant
ACTIVATED_TEXTS = {
    "plan": "Gut, „{text}“ ist eingeplant.",
    "rhythm": "Notiert: „{text}“.",
    "stock": "Notiert: „{text}“.",
    "fact": "Notiert: „{text}“.",
    "word": "Gut, „{text}“ ist für mich ein normales Wort.",
}
REJECTED_TEXTS = {
    "plan": "Gut, „{text}“ plane ich nicht ein.",
    "rhythm": "Gut, „{text}“ lasse ich weg.",
    "stock": "Gut, „{text}“ lasse ich weg.",
    "fact": "Gut, „{text}“ lasse ich weg.",
    "word": "Gut, „{text}“ behandle ich als Namen.",
}
CHANGE_REJECTED_TEXT = "Gut, „{text}“ bleibt, wie es war."  # the no to a change of what is stored already
STEP_TEXTS = {
    "done": "Danke, „{text}“ ist erledigt.",
    "move": "Verschoben: „{text}“.",
    "drop": "Gestrichen: „{text}“.",
    "assign": "Abgegeben: „{text}“.",
}
PLAN_FINISHED_NOTE = " Damit ist „{title}“ fertig."
FORGOTTEN_TEXT = "Vergessen und gelöscht."
NOT_OPEN_TEXT = "Unter der Nummer ist kein Vorschlag offen."
STEP_NUMBER_TEXT = "{n} ist ein Schritt, kein Vorschlag. Wenn er gemacht ist, schreib: erledigt {n}."
UNSEEN_TEXT = "Den kennst du noch nicht ganz."  # above the whole proposal
ENTRY_PAST_TEXT = "Der Termin ist schon vorbei, eingeplant ist nichts."
STEP_PAST_TEXT = "Der Tag ist schon vorbei, verschoben ist nichts."
ENTRY_FAILED_TEXT = "Das hat nicht geklappt, geändert hat sich nichts."
ENTRY_EXPIRED_PREFIX = "Das ist mehr als 10 Minuten her. "
NEW_DAY_PREFIX = "Inzwischen hat ein neuer Tag begonnen. "  # a talk ends at midnight
# What did not happen, by the question that got no `ja` in time.
UNDONE_TEXTS = {
    "save": "Die Erinnerung von eben ist nicht gespeichert.",
    "activate": "Der Vorschlag bleibt offen.",
    "forget": "Nichts vergessen.",
    "choice": "Nichts geändert.",
    "done": "Nichts geändert.",
    "move": "Nichts geändert.",
    "drop": "Nichts geändert.",
    "assign": "Nichts geändert.",
    "thoughts": "Davon ist nichts festgehalten.",
    "later": "Nichts geändert.",
    "away": "Nichts geändert.",
    "care": "Nichts geändert.",
    "goes": "Nichts geändert.",
    "enter": "Eingetragen ist nichts.",
    "talk": "Davon ist nichts gespeichert.",
}
NOT_CHANGED_TEXT = "Darum habe ich nichts geändert. Schreib mir kurz, was jetzt gelten soll."
KEEP_REST_TEXT = "Bisher nicht gespeichert: {what}. Soll ich mir das merken?"
NOT_AGREED_TEXT = "Den Vorschlag von eben habe ich nicht gespeichert."  # above the reply to a command instead of a yes
# After the yes to several things (part W6-0).
GATHERED_TEXT = "Gut, mache ich so."
NOT_TOUCHED_TEXT = "Das hat sich inzwischen geändert, ich lasse es so: {left}."
# instead of a yes or no to "Meinst du mich?" (`feedback.UNSURE_TEXT`)
LEFT_TEXT = "Den Satz von eben habe ich nicht notiert, auch nicht als Feedback."
LAPSED_TEXT = "Die Frage von eben gilt nicht mehr."  # above the reply to a command that came instead of a yes or no

RECEIPT_TEXT = "Danke, „{text}“ ist erledigt."
OPEN_NOTE = " Noch offen: {n}."
LATER_TEXT = "Gut, ich melde mich am {when} noch einmal: „{text}“."
SNOOZE_UNCLEAR_TEXT = (
    "Wie lange soll ich warten? Es geht von 5 Minuten bis 24 Stunden, zum Beispiel: später 2 "
    "Stunden. Sagst du nichts dazu, sind es 30 Minuten."
)
NOTHING_OPEN_TEXT = "Gerade wartet nichts auf dich."
NO_ALARM_OPEN_TEXT = "Gerade wartet keine Erinnerung auf dich."  # if a proposal waits
LATER_FAILED_TEXT = "Das Verschieben hat nicht geklappt, die Erinnerung bleibt offen."

# What the parents tell about the family (part V9). `chat_facts` reads every example here; a test holds that.
_SKIP = ". Oder: Überspringen"
BIRTHDAY_HINT = (
    "Ich brauche Tag, Monat und Jahr mit vier Ziffern, und der Tag darf nicht in der Zukunft "
    "liegen, zum Beispiel: … 04.05.2021"
)
ANSWER_HINTS = {
    "self": "Ich bin nicht sicher, was davon der Name ist. Schreib mir nur Vor- und Nachnamen" + _SKIP,
    "partner": ("Ich bin nicht sicher, was davon der Name ist. Schreib mir nur Vor- und Nachnamen, oder: keiner")
    + _SKIP,
    "children": (
        "Wer davon eure Kinder sind, weiß ich nicht sicher. Schreib Name und Geburtstag, mehrere mit "
        "Komma: … 04.05.2021"
    )
    + _SKIP,
    "institutions": "Ich bin nicht sicher, was davon die Kita oder Schule ist. Schreib nur den Namen, oder: keine"
    + _SKIP,
    "animals": ("Ich bin nicht sicher, was davon euer Tier ist. Schreib nur den Namen, mehrere mit Komma, oder: keine")
    + _SKIP,
    "address": "Straße und Ort erkenne ich darin nicht. Schreib beides, mit einem Komma dazwischen" + _SKIP,
    "paper": ("Den Tag erkenne ich darin nicht. Zum Beispiel: mittwochs, oder: alle 2 Wochen mittwochs, oder: keiner")
    + _SKIP,
    "birthday": BIRTHDAY_HINT + _SKIP,
    "shoe": "Die Schuhgröße erkenne ich darin nicht. Zum Beispiel: 27, oder: Fuß 168 mm" + _SKIP,
    "food": "Wie viel ihr habt, erkenne ich darin nicht. Zum Beispiel: 40 Dosen, 2 am Tag" + _SKIP,
    "relatives": "Ich brauche den Namen und den Tag mit Jahr. Zum Beispiel: Oma … 13.02.1955" + _SKIP,
    "circumstances": "Schreib es mir bitte in einem ganzen Satz" + _SKIP,
}
SENTENCE_HINTS = {
    "animal": "Wie euer Tier heißt, habe ich nicht verstanden. Zum Beispiel: Unser Tier heißt …",
    "person": (
        "Wen du meinst, habe ich nicht verstanden. Zum Beispiel: Unser Kind heißt … · Unsere Oma "
        "heißt …, geboren am 13.02.1955"
    ),
    "shoe": "Die Schuhgröße habe ich nicht verstanden. Zum Beispiel: … hat Schuhgröße 28",
    "place": "Die Adresse habe ich nicht verstanden. Zum Beispiel: Unsere Straße heißt … · Wir wohnen in …",
    "institution": "Den Namen habe ich nicht verstanden. Zum Beispiel: Unsere Kita heißt …",
    "practice": "Den Namen habe ich nicht verstanden. Zum Beispiel: Unser Kinderarzt heißt …",
    "rhythm": (
        "Wie oft das ist, habe ich nicht verstanden. Ich kann jede Woche, alle paar Wochen und alle "
        "paar Monate. Zum Beispiel: Papiermüll jeden Mittwoch · Papiermüll alle 2 Wochen mittwochs"
    ),
    "stock": "Wie viel ihr habt, habe ich nicht verstanden. Zum Beispiel: Katzenfutter: 40 Dosen, 2 am Tag",
    "note": "Was soll ich mir merken? Schreib einen Satz bis 200 Zeichen dahinter: Merke dir: …",
    "any": (
        "Das wollte ich mir merken, habe es aber nicht verstanden. Sag es mir bitte einzeln, zum "
        "Beispiel: Unser Tier heißt … · Unser Kind heißt … · Unsere Kita heißt …"
    ),
}
LETTERS_HINT = (
    "In dem Namen stecken Buchstaben aus einem anderen Alphabet, die nur so aussehen wie unsere. "
    "Tipp ihn bitte selbst noch einmal."
)
EVERYDAY_HINT = (
    "{word} ist auch ein Alltagswort, darum nehme ich es nicht als Namen. Heißt es wirklich so, schreib: {sentence}"
)
NAME_SENTENCES = {
    "self": "Ich heiße {word}",
    "partner": "Der andere Elternteil heißt {word}",
    "children": "Unser Kind heißt {word}",
    "institutions": "Unsere Kita heißt {word}",
    "animals": "Unser Tier heißt {word}",
}
WEEKDAY_HINT = "An welchem Tag? Schreib es in einem Satz, zum Beispiel: {text} mittwochs"
FIRST_DAY_HINT = "Ab wann? Schreib es in einem Satz, zum Beispiel: {text} ab {day}"
QUIET_HINT = "Von 23 bis 6 Uhr melde ich mich nie. Nenn mir eine andere Zeit, zum Beispiel: {text}"
DAILY_USE_HINT = "Wie viel davon braucht ihr am Tag? Schreib es in einem Satz, zum Beispiel: {text}, 2 am Tag"
FORGET_HINT = (
    "Was soll ich vergessen? Schreib Name oder Nummer dahinter: Vergiss …\nAlles, was ich weiß, zeigt: Was weißt du?"
)

PERSON_TEXTS = {  # with no word of the family for them, as "Oma"
    "child": "{name} ist euer Kind",
    "relative": "{name} ist mit euch verwandt",
    "other": "{name} gehört zu eurem Umfeld",
}
CALLED_TEXT = "{name} ist {your} {called}"
OWN_PERSON_TEXT = "Du heißt {name}"
OTHER_PARENT_TEXT = "{name} ist der andere Elternteil"
FACT_TEXTS = {
    "animal": "{name} ist ein Tier von euch.",
    "place": "{name} gehört zu eurer Adresse.",
    "institution": "{name} ist {kind}.",
    "practice": "Eure Praxis heißt {name}.",
    "circumstance": "{name}, daran denke ich beim Planen.",
}
RHYTHM_TEXT = "{text}, {cadence}, zuerst am {first}. {report}"
REPORT_WEEK_TEXT = "Ich melde mich am {day} um {clock} Uhr."
REPORT_DAYS_TEXT = "Ich melde mich {days} vorher um {clock} Uhr."
REPORT_BRIEFING_TEXT = "Es steht {days} vorher im Briefing."
STOCK_TEXT = (
    "{label}: {counted} {amount}, {per_day} am Tag. Ich melde mich, bevor es knapp wird, mit "
    "{lead} Tagen für die Lieferung und {buffer} Tagen Reserve."
)
NEVER_SENT_NOTE = " Das geht nie an Claude."

# The questions about the family (part V9). None of them can be answered with ja or nein.
QUESTION_TEXTS = {
    "self": "Wie heißt du? Am besten mit Nachnamen.",
    "partner": "Wie heißt der andere Elternteil? Gibt es keinen, schreib: keiner.",
    "children": "Wie heißen eure Kinder, und wann sind sie geboren? Schreib es so, mehrere mit Komma: … 04.05.2021",
    "institutions": "Wie heißt eure Kita oder Schule? Habt ihr keine, schreib: keine.",
    "animals": (
        "Habt ihr Haustiere, und wie heißen sie? Die Namen ersetze ich, bevor etwas an Claude geht. "
        "Sonst schreib: keine."
    ),
    "address": (
        "Wo wohnt ihr? Straße und Ort, mit einem Komma dazwischen. Beides bleibt auf diesem Gerät. "
        "Ich brauche es nur, um es zu ersetzen, bevor etwas an Claude geht."
    ),
    "paper": ("Wann wird bei euch der Papiermüll geholt? Zum Beispiel: mittwochs, oder: alle 2 Wochen mittwochs"),
    "birthday": "Wann ist {name} geboren? Zum Beispiel: 04.05.2021",
    "shoe": "Welche Schuhgröße hat {name} gerade? Dann denke ich rechtzeitig an Winter- und Sommerschuhe. "
    "Zum Beispiel: 27, oder: Fuß 168 mm",
    "food": "Welches Futter bekommt {name}, und wie viel habt ihr noch? Zum Beispiel: 40 Dosen, 2 am Tag",
    "relatives": (
        "Wer hat noch Geburtstag, an den ich denken soll? Zum Beispiel: Oma … 13.02.1955. Sonst schreib: keiner."
    ),
    "circumstances": "Wer springt ein, wenn ein Kind krank ist? Ein ganzer Satz wäre gut.",
}
AGAIN_TEXTS = {"animals": "Wie heißt euer Tier dann? Habt ihr keins, schreib: keine."}  # after a nein
# One whole sentence for each question: it counts at any time, also when moss does not ask.
EXAMPLE_SENTENCES = {
    "self": "Ich heiße …",
    "partner": "Mein Partner heißt …",
    "children": "Unser Kind heißt …",
    "institutions": "Unsere Kita heißt …",
    "animals": "Unser Tier heißt …",
    "address": "Unsere Straße heißt …",
    "paper": "Papiermüll jeden Mittwoch",
    "birthday": "Unser Kind heißt …, geboren am 05.01.2022",
    "shoe": "… hat Schuhgröße 28",
    "food": "Katzenfutter: 40 Dosen, 2 am Tag",
    "relatives": "Unsere Oma heißt …, geboren am 13.02.1955",
    "circumstances": "Merke dir: …",
}
# What a gap means, said when the question is left out (residual V9-R1).
GAP_TEXTS = {
    "animals": "Heißt ein Tier wie ein normales Wort, kann der Name an Claude gehen.",
    "address": "Eine Straße mit Hausnummer erkenne ich auch so. Ohne Hausnummer kann der Name an Claude gehen.",
    "institutions": "Besteht der Name eurer Kita oder Schule aus normalen Wörtern, kann er an Claude gehen.",
}
_ONCE = " Sonst schreib: Überspringen. Dann frage ich nicht noch einmal."
RETURN_TEXTS = {
    "animals": (
        "Übrigens: Eure Haustiere kenne ich noch nicht, darum kann ich ihre Namen nicht immer "
        "ersetzen. Wie heißen sie? Habt ihr keine, schreib: keine."
    )
    + _ONCE,
    "address": (
        "Übrigens: Eure Straße kenne ich noch nicht, darum kann ich sie nicht immer ersetzen. Wo "
        "wohnt ihr? Straße und Ort, mit einem Komma dazwischen."
    )
    + _ONCE,
    "institutions": (
        "Übrigens: Eure Kita oder Schule kenne ich noch nicht, darum kann ich den Namen nicht immer "
        "ersetzen. Wie heißt sie? Habt ihr keine, schreib: keine."
    )
    + _ONCE,
}
HELLO_TEXT = (
    "Hallo! Ein paar Fragen, dann kenne ich euch. Neues gilt erst nach deinem Ja. Eine "
    "auslassen: Überspringen. Aufhören: Schluss."
)
SKIPPED_TEXT = "Gut."
LEFT_OUT_TEXTS = {
    "self": "Gut, deinen Namen lasse ich aus.",
    "partner": "Gut, den anderen Elternteil lasse ich aus.",
    "children": "Gut, die Kinder lasse ich aus.",
    "institutions": "Gut, Kita und Schule lasse ich aus.",
    "animals": "Gut, die Haustiere lasse ich aus.",
    "address": "Gut, eure Straße lasse ich aus.",
    "paper": "Gut, den Papiermüll lasse ich aus.",
    "birthday": "Gut, den Geburtstag von {name} lasse ich aus.",
    "shoe": "Gut, die Schuhgröße von {name} lasse ich aus.",
    "food": "Gut, das Futter für {name} lasse ich aus.",
    "relatives": "Gut, weitere Geburtstage lasse ich aus.",
    "circumstances": "Gut, wer bei Krankheit einspringt, lasse ich aus.",
}
STAYS_PROPOSED_TEXT = "{name} ist noch nicht bestätigt. Das geht auch später: ja {number}"
ENDED_TEXT = "Gut, Schluss für jetzt. Weiter geht es mit: Fragen"
NO_QUESTION_TEXT = "Gerade habe ich nichts gefragt. Weiter geht es mit: Fragen"
ALL_KNOWN_TEXT = "Das Wichtigste weiß ich jetzt."
ALL_ASKED_TEXT = "Das war das Wichtigste."
MORE_TEXT = " Ich hätte noch {n}{about}. Wenn du magst, schreib: Fragen"
NO_MORE_TEXT = "Mehr Fragen habe ich gerade nicht."
STILL_POSSIBLE_TEXT = " Was du ausgelassen hast, geht jederzeit, zum Beispiel: {sentence}"
# behind a command for a plan
NOT_KEPT_TEXT = (
    "Das habe ich nicht gemacht und nichts davon gespeichert. Eben ging es um einen Namen, und "
    "hier könnte einer stehen, den ich noch nicht kenne. Ab {time} Uhr geht es, versuch es dann "
    "noch einmal."
)
NOT_KEPT_WAITING_TEXT = (
    "Das habe ich nicht gemacht und nichts davon gespeichert. Da könnte ein Name stehen, den ich "
    "noch nicht kenne. Ich warte noch auf {what}. Ab {time} Uhr geht es auch ohne, versuch es "
    "dann noch einmal."
)
WAITS_FOR_YES_TEXT = "dein Ja oder Nein zu {name} ({numbers})"
WAITS_FOR_TEXTS = {
    "self": "deinen Namen",
    "partner": "den Namen des anderen Elternteils",
    "children": "die Namen eurer Kinder",
    "institutions": "den Namen von Kita oder Schule",
    "animals": "die Namen eurer Haustiere",
    "address": "eure Adresse",
    "paper": "den Tag für das Altpapier",
    "birthday": "einen Geburtstag",
    "shoe": "eine Schuhgröße",
    "food": "eine Angabe zum Futter",
    "relatives": "die Namen eurer Verwandten",
    "circumstances": "einen Satz über euren Alltag",
}
STOPPED_TEXT = (
    "Meinst du meine Frage von eben? Dann schreib einen ganzen Satz, zum Beispiel: {sentence}\n"
    "Gleich nach so einer Frage schicke ich nichts Kurzes an Claude, da könnte ein Name stehen. "
    "Meinst du etwas anderes, sag es mir in zehn Minuten noch einmal."
)
RIGHT_TEXT = " Passt das so?"
YES_OR_NO_TEXT = "Sag kurz ja oder nein: {text} Passt das so?"
OTHER_NAME_TEXT = " Heißt es anders, schreib: Nein, …"
EVERYDAY_CORRECTION_TEXT = (
    " {word} ist auch ein Alltagswort. Ist es wirklich der Name, sag erst nein und schreib danach: {sentence}"
)
FROM_OTHER_TEXT = "Vom anderen Elternteil: {text}"
SOMEBODY_ELSE_TEXT = "Oder ist das noch jemand? "
BEFORE_TEXT = " Bisher: {text}"
STOCK_BEFORE_TEXT = "{amount} vom {day}, {per_day} am Tag."
KNOWN_TEXT = "Das weiß ich schon: {text}"
SEVERAL_TEXT = "Da gibt es mehrere: {names}. Schreib mir bitte den ganzen Namen."
RULE_HINT_TEXT = "Wie heißt eure Regel? Schreib einen Satz bis 200 Zeichen dahinter: Regel: …"
RULE_KNOWN_TEXT = "Das weiß ich schon, ab jetzt gilt es als eure Regel."
NEW_RULE_TEXT = (
    "Eure neue Regel: {text}.{note} Daran halte ich mich beim Planen, und ihr könnt sie beide "
    "schon jetzt lesen. Passt das so?"
)
OTHER_KIND_TEXT = "Das kann ich mir dazu nicht merken. Ich weiß: {text}"
WHO_IS_TEXT = "Wer ist {name}: euer Kind, verwandt, befreundet oder ein Tier?"
BIRTHDAY_TITLE = "Geburtstag von {name}"
WHO_MAY_WRITE_TEXT = "Mir schreiben könnt bisher nur ihr Eltern. Das wird am Raspberry Pi festgelegt, nicht hier."
OVERVIEW_TEXT = "Das weiß ich"
FAMILY_TEXT = "Euch kenne ich"
FAMILY_HOW_TEXT = (
    "Fehlt jemand, schreib: … gehört zur Familie. Stimmt ein Name nicht: … heißt eigentlich … "
    "Soll jemand weg: Vergiss …"
)
NO_FAMILY_TEXT = "Ich kenne noch niemanden von euch. Fang gern an, zum Beispiel: Unser Kind heißt …"
NOBODY_TEXT = "{name} kenne ich noch nicht. Sag mir erst, wer das ist, zum Beispiel: Unser Kind heißt {typed}"
TAKEN_TEXT = "{name} ist schon der andere Elternteil. Schreib mir deinen eigenen Namen, zum Beispiel: {sentence}"
HOW_TO_TELL_TEXT = (
    "So kann ich mir das noch nicht merken. Diese Sätze gehen:\nUnser Tier heißt …\nUnser Kind "
    "heißt …\nPapiermüll jeden Mittwoch"
)

# What moss knows, and forgetting it (`chat_known`). Stored text comes in through `quote`.
NOTHING_KNOWN_TEXT = "Dazu weiß ich nichts."  # also for what only the other parent may see
DONE_PLAN_TEXT = "Schon fertig, nachlesen: zeig {number}"
NOTHING_YET_TEXT = "Noch nichts. Zum Kennenlernen schreib: Fragen"
MORE_ABOUT_TEXT = "Mit Nummern: Was weißt du über {about}? Löschen: Vergiss … (Name oder Nummer)"
CONFIRM_TEXT = "ja {number} oder nein {number}"
CONFIRM_WORD_TEXT = "normales Wort: ja {number}, Name: nein {number}"
WHICH_TO_FORGET_TEXT = "Da gibt es mehrere: {names}. Schreib die Nummer dazu, zum Beispiel: {command}"
FORGET_TEXT = "Soll ich {name} vergessen?"
FORGET_CHANGE_TEXT = "Soll ich die Änderung an {name} vergessen? Dann gilt wieder, was vorher war."
FORGET_WORD_TEXT = "Soll ich vergessen, was du mir zu dem Wort {name} gesagt hast?"
FORGET_REMINDER_TEXT = "Soll ich deine Erinnerung {text} vergessen?"
NEVER_AGAIN_TEXT = "Vorschlagen werde ich sie dann nicht mehr."
GOES_ALONG_TEXT = "Das wird mit gelöscht: {names}."
STAYS_TEXT = "Das bleibt: {names}."
# always the same, without a number: some of these answers can be private ones of the other parent
WORDS_AGAIN_TEXT = "Welche Wörter für euch normal sind, vergesse ich dann auch und frage bei Bedarf neu."
OPENED_TEXT = "Danach kann wieder an Claude gehen: {names}."
# below a `ja 14` to a change: nobody has read the question there, and the old name is gone by now
OLD_NAME_TEXT = "Der alte Name kann jetzt wieder an Claude gehen."
YES_NO_TEXT = "Ja oder nein?"
# No question: below it can stand one about a word, and a "ja" has to mean that one.
MEANT_TEXT = "Wenn du {name} meinst, schreib: {command}"

# A word the filter does not know, and the answer to the last line of the weekly briefing.
WORD_QUESTION_TEXT = "Eine Frage noch: {word} kenne ich nicht. Ist das ein normales Wort? Bei einem Namen sag nein."
# The first example has no name: nobody must think that moss takes a friend for an animal.
WHO_IS_IT_TEXT = "Wenn du magst, sag mir, wer das ist, zum Beispiel: Unsere Freundin heißt … · {sentence}"
USEFUL_THANKS_TEXT = "Danke, das merke ich mir."
NO_BRIEFING_YET_TEXT = "Danke. Einen Wochenbrief gab es noch nicht, darum merke ich mir nichts."
