"""Fixed German texts of the terminal channel (synthetic, no tabs).

A command in a text can be typed as it stands and does what the text says. A name is never made up for an example, a
parent could send it as it is: "…" stands there, and with it nothing is stored.
"""

_NO_MARKS = dict.fromkeys(map(ord, '„“”"'))


def quote(text: str) -> str:
    """The one way for a stored text into a message, so that it never speaks as moss."""
    return f"„{text.translate(_NO_MARKS)}“"


HELP_TEXT = (
    "moss ist dein Familienassistent, ein Computerprogramm, kein Mensch.\n"
    "Vorausdenken: plane Sommerfest am 5. Juli\n"
    "Ansehen, antworten: zeig 14, antwort 14: 8 Kinder\n"
    "Schritte: erledigt 37, verschiebe 37 auf Freitag, ich 37, 37 wartet\n"
    "Schreiben: vorbereiten 14: Einladung\n"
    "Erinnern: Erinnere mich morgen um 15 Uhr an das Paket\n"
    "Danach: erledigt, oder später (nach 30 Minuten noch einmal)\n"
    "Merken: Papiermüll jeden Mittwoch. Für immer: Regel: …\n"
    "Wissen: Was weißt du?, Vergiss …, Fragen. Missverstanden: Protokoll an\n"
    "Alles loswerden: Kopf leeren: Turnbeutel, Kita-Zettel, Geschenk\n"
    "Nächstes Mal: Beim nächsten Schwimmen: Badekappe einpacken\n"
    "Voller Tag: Land unter. Verreist: Ich bin Dienstag bis Donnerstag weg\n"
    "Nachfragen: Was ist am Samstag? Wie lange reicht das Futter?\n"
    "Betreuung: Kita zu: 7.5., 2.8. bis 20.8.\n"
    "Ruhe: Pause (2 Stunden), Weiter beendet sie. Einstellen: Einspielen\n"
    "Bestätigen: ja oder nein. Neues gilt erst nach deinem Ja."
)
# What moss does and never does, said once: at the first contact.
INTRO_TEXT = (
    "Ich denke für euch voraus und erinnere euch. Ich bestelle nichts und schreibe niemandem außer euch. "
    "Stimmt etwas nicht, schreib: zurück. Willst du zwei Stunden Ruhe, schreib: Pause\n"
)
# Above the reply to the very first message. After a hello `HELLO_TEXT` goes on with the rules and the first question.
WELCOME_TEXT = "Hallo! Ich bin moss, ein Computerprogramm, kein Mensch.\n" + INTRO_TEXT
FIRST_CONTACT_TEXT = (
    WELCOME_TEXT + "Neues gilt erst nach deinem Ja. Damit ich eure Familie kennenlerne, schreib: Fragen\n"
)
# Behind the help and the first hello, whenever there is an access to Claude.
CLAUDE_NOTICE = (
    "Was ich nicht selbst verstehe oder wobei ich weiterdenken soll, liest Claude, ein Sprachmodell von Anthropic "
    "in den USA. "
    "Namen, die ich kenne, ersetze ich vorher durch Platzhalter. Was ich als Gesundheit erkenne, schicke ich nicht. "
    "Gespeichert wird nur, was du mit ja bestätigst."
)

PAUSED_TEXT = "Pause bis {until} Uhr. Bis dahin schicke ich dir keine Erinnerungen. Mit Weiter geht es sofort weiter."
PAUSE_NOTE = "Du hast Pause bis {until} Uhr. Die Erinnerung kommt erst dann."
RESUMED_TEXT = "Pause beendet. Wartende Erinnerungen schicke ich dir gleich."
NOT_PAUSED_TEXT = "Es läuft gerade keine Pause."
PAUSE_HINT_TEXT = "Wenn du eine Pause möchtest, schreibe nur: Pause"

UNKNOWN_TEXT = "Das habe ich nicht verstanden. Schreibe Hilfe für eine Übersicht."
NOT_YET_TEXT = "Das kann ich noch nicht."  # an intent whose part is not built yet
HEALTH_TEXT = (
    "Das klingt nach Gesundheit, das schicke ich nicht an Claude. Schreib mir bitte Tag, Uhrzeit und Text, "
    "zum Beispiel: Erinnere mich am Freitag um 14 Uhr an den Zahnarzt."
)
HEALTH_LONG_TEXT = (
    "In dem Text geht es auch um Gesundheit, darum schicke ich ihn nicht an Claude. "
    "Schreib mir bitte in einem eigenen Satz, woran ich dich wann erinnern soll."
)
HOUR_OR_HOUSE_TEXT = (
    "Bei „{number}“ weiß ich nicht, ob du eine Uhrzeit oder eine Hausnummer meinst, deshalb schicke ich es nicht an "
    "Claude. Schreib die Uhrzeit bitte mit „Uhr“, zum Beispiel: Erinnere mich am Freitag um 19 Uhr an den Elternabend."
)
DOWN_TEXT = (
    "Ich kann gerade nicht nachdenken. Einfache Sätze verstehe ich trotzdem, "
    "zum Beispiel: Erinnere mich morgen um 15 Uhr an das Paket."
)
QUOTA_TEXT = (
    "Mein Kontingent für Claude ist gerade aufgebraucht. Einfache Sätze verstehe ich weiter, "
    "zum Beispiel: Erinnere mich morgen um 15 Uhr an das Paket."
)
DAMAGED_TEXT = (
    "Mein Gedächtnis ist beschädigt. Wer moss eingerichtet hat, muss es sich ansehen. Bis dahin schicke ich nichts an "
    "Claude. Deine Erinnerungen kommen weiter, und einfache Sätze verstehe ich auch, "
    "zum Beispiel: Erinnere mich morgen um 15 Uhr an das Paket."
)

ASK_TEXT = "Erinnerung am {when}: „{text}“\nRichtig? Antworte ja oder nein."
SAVED_TEXT = "Gespeichert: „{text}“. Ich erinnere dich am {when}."
SAVED_FOR_TEXT = "Gespeichert: „{text}“. Ich erinnere {name} am {when}."
ONLY_YOU_TEXT = "Nur für dich."
KEPT_PRIVATE_TEXT = "Gut, die Erinnerung „{text}“ ist nur für dich."
BACK_HINT = "Stimmt das nicht? Schreib: zurück"
NOTHING_BACK_TEXT = "Mehr kann ich nicht zurücknehmen."
NOT_BACK_TEXT = "Das kann ich nicht zurücknehmen."
WAY_OUT_TEXT = " Wenn es weg soll, schreib: {how}"
CHANGE_TEXT = " Ändern kannst du es so: {how}"
# To an answer that was sent before the question (Signal): nothing happens, the question stays open.
BEFORE_QUESTION_TEXT = "Das kam vor meiner Frage. Bitte antworte noch einmal."
BEFORE_ALARM_TEXT = "Das kam vor meiner Erinnerung {text}. Meinst du die, antworte noch einmal."
CROSSED_QUESTION_TEXT = "{text} kam vor meiner Frage. Beantworte bitte erst die, dann schick das noch einmal."
CROSSED_TEXT = "{text} kam vor meiner letzten Nachricht. Lies sie bitte erst, dann schick das noch einmal."
STILL_ASKED_TEXT = "Meine Frage ist noch offen."
# to `erledigt` while a question waits for yes or no
ASKED_ABOVE_TEXT = "Die Frage oben wartet noch."
ASKED_ABOVE_HINT = " Meinst du {text}, schreib: {word} erledigt"
# to an `ok` where only a `ja` counts
UNSURE_ALARM_TEXT = "Meinst du die neue Erinnerung „{text}“? Dann schreib ja."
UNSURE_FORGET_TEXT = "Das lässt sich nicht zurücknehmen. Soll ich es vergessen, dann schreib ja."
BEFORE_ANSWER_TEXT = "Das kam vor meiner letzten Antwort. Offen ist noch {text}: Meinst du die, antworte noch einmal."
ALREADY_LATER_TEXT = "„{text}“ habe ich schon auf später verschoben."
ALREADY_LATER_AT_TEXT = "„{text}“ habe ich schon verschoben. Ich erinnere dich am {when} noch einmal."
# to `erledigt` and `später`, if moss does not know whether this reminder has arrived
UNCLEAR_ALARM_TEXT = (
    "Ich weiß nicht, ob meine Erinnerung {text} schon bei dir war. Meinst du die, antworte noch einmal. "
    "Meinst du eine andere, antworte direkt auf sie."
)
QUOTED_SEVERAL_TEXT = (
    "Diese Erinnerung habe ich mehrmals geschickt, und ich weiß nicht, welche du meinst. "
    "Schreib es ohne Zitat, dann gilt es für die letzte."
)
WHAT_HOUR_TEXT = "Um wie viel Uhr? Schreib zum Beispiel: um 9"
TWO_REMINDERS_TEXT = (
    "Das sind zwei Erinnerungen, und ich merke mir immer nur eine auf einmal. Schick sie mir bitte einzeln, "
    "gespeichert habe ich noch nichts."
)
QUOTED_GONE_TEXT = "Die Erinnerung, auf die du antwortest, wartet nicht mehr. Es hat sich nichts geändert."
DISCARDED_TEXT = "Verworfen. Es wurde nichts gespeichert."
EXPIRED_TEXT = "Das ist mehr als 10 Minuten her. Es wurde nichts gespeichert. Bitte schreib die Erinnerung noch einmal."
PAST_TEXT = "Der Zeitpunkt ist schon vorbei. Es wurde nichts gespeichert."
FAILED_TEXT = "Das konnte ich nicht speichern."
DROPPED_PREFIX = "Das war kein ja oder nein, also habe ich nichts gespeichert.\n"
NO_TIME_TEXT = "Wann soll ich dich erinnern? Schreib zum Beispiel: Erinnere mich morgen um 15 Uhr an den Zahnarzt."
NO_TIME_FOR_TEXT = (  # the code understands the example alone, whatever the text is
    "Wann soll ich dich an ‚{text}‘ erinnern? Schreib es mir bitte in einem Satz, "
    "zum Beispiel: Erinnere mich morgen um 15 Uhr an {text}."
)
NO_TEXT_TEXT = "Woran soll ich dich erinnern? Schreib zum Beispiel: Erinnere mich morgen um 15 Uhr an den Zahnarzt."

# The memory (part V3): the answers to `ja`, `nein` and `ja 14`. No text names the number: one that does not exist and
# one that belongs to the other parent read the same.
PLANNED_TEXT = "Eingeplant."  # to a "passt": it is clear which plan is meant
ACTIVATED_TEXTS = {
    "plan": "Eingeplant: „{text}“.",
    "rhythm": "Gemerkt: „{text}“.",
    "stock": "Gemerkt: „{text}“.",
    "fact": "Gemerkt: „{text}“.",
    "word": "Gut, „{text}“ ist für mich ein normales Wort.",
}
REJECTED_TEXTS = {
    "plan": "Gut, „{text}“ plane ich nicht ein.",
    "rhythm": "Gut, „{text}“ merke ich mir nicht.",
    "stock": "Gut, „{text}“ merke ich mir nicht.",
    "fact": "Gut, „{text}“ merke ich mir nicht.",
    "word": "Gut, „{text}“ behandle ich als Namen.",
}
CHANGE_REJECTED_TEXT = "„{text}“ bleibt, wie es war."  # the no to a change of what is stored already
STEP_TEXTS = {
    "done": "Erledigt: „{text}“.",
    "move": "Verschoben: „{text}“.",
    "drop": "Gestrichen: „{text}“.",
    "assign": "Übergeben: „{text}“.",
}
PLAN_FINISHED_NOTE = " Damit ist „{title}“ fertig."
FORGOTTEN_TEXT = "Vergessen. Der Eintrag ist gelöscht."
NOT_OPEN_TEXT = "Unter dieser Nummer ist kein Vorschlag offen."
STEP_NUMBER_TEXT = "{n} ist ein Schritt, kein Vorschlag. Ist er gemacht, schreib: erledigt {n}."
UNSEEN_TEXT = "Den hast du noch nicht ganz gesehen."  # above the whole proposal
ENTRY_PAST_TEXT = "Der Termin ist schon vorbei. Ich habe nichts eingeplant."
STEP_PAST_TEXT = "Der Tag ist schon vorbei. Ich habe nichts verschoben."
ENTRY_FAILED_TEXT = "Das konnte ich nicht übernehmen. Es hat sich nichts geändert."
ENTRY_EXPIRED_PREFIX = "Das ist mehr als 10 Minuten her. "
# What did not happen, by the question that got no `ja` in time.
UNDONE_TEXTS = {
    "save": "Die Erinnerung von eben habe ich nicht gespeichert.",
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
}
# After the yes to several things (part W6-0).
GATHERED_TEXT = "Gut, das habe ich übernommen."
NOT_TOUCHED_TEXT = "Nicht angefasst, weil es sich inzwischen geändert hat: {left}."
LAPSED_TEXT = "Die Frage von eben gilt nicht mehr."  # above the reply to a command that came instead of a yes or no

RECEIPT_TEXT = "Erledigt: „{text}“. Danke."
OPEN_NOTE = " Noch offen: {n}."
LATER_TEXT = "Gut, ich erinnere dich am {when} noch einmal an „{text}“."
SNOOZE_UNCLEAR_TEXT = (
    "Wie lange soll ich warten? Schreib zum Beispiel: später 2 Stunden oder später 20 Minuten. "
    "Es geht von 5 Minuten bis 24 Stunden. Ohne Angabe sind es 30 Minuten."
)
NOTHING_OPEN_TEXT = "Es wartet gerade nichts auf deine Antwort."
LATER_FAILED_TEXT = "Das konnte ich nicht verschieben. Die Erinnerung bleibt offen."

# What the parents tell about the family (part V9). `chat_facts` reads every example here; a test holds that.
_SKIP = ". Oder: Überspringen"
BIRTHDAY_HINT = (
    "Ich brauche Tag, Monat und Jahr mit vier Ziffern, und der Tag darf nicht in der Zukunft liegen. "
    "Schreib zum Beispiel: … 04.05.2021"
)
ANSWER_HINTS = {
    "self": "Das kann ich nicht als Namen lesen. Schreib nur den Vornamen und den Nachnamen" + _SKIP,
    "partner": "Das kann ich nicht als Namen lesen. Schreib nur den Vornamen und den Nachnamen, oder: keiner" + _SKIP,
    "children": "Das kann ich nicht als Kinder lesen. Schreib den Namen und den Geburtstag, mehrere mit Komma: "
    "… 04.05.2021" + _SKIP,
    "institutions": "Das kann ich nicht als Kita oder Schule lesen. Schreib nur den Namen, oder: keine" + _SKIP,
    "animals": "Das kann ich nicht als Namen eines Tieres lesen. "
    "Schreib nur den Namen, mehrere mit Komma, oder: keine" + _SKIP,
    "address": "Das kann ich nicht als Straße und Ort lesen. Schreib beides, mit einem Komma dazwischen" + _SKIP,
    "paper": "Das kann ich nicht als Tag lesen. "
    "Schreib zum Beispiel: mittwochs, oder: alle 2 Wochen mittwochs, oder: keiner" + _SKIP,
    "birthday": BIRTHDAY_HINT + _SKIP,
    "shoe": "Das kann ich nicht als Schuhgröße lesen. Schreib zum Beispiel: 27, oder: Fuß 168 mm" + _SKIP,
    "food": "Das kann ich nicht als Vorrat lesen. Schreib zum Beispiel: 40 Dosen, 2 am Tag" + _SKIP,
    "relatives": "Ich brauche den Namen und den Tag mit Jahr. Schreib zum Beispiel: Oma … 13.02.1955" + _SKIP,
    "circumstances": "Schreib es mir bitte in einem ganzen Satz" + _SKIP,
}
SENTENCE_HINTS = {
    "animal": "Das Tier habe ich nicht verstanden. Schreib zum Beispiel: Unser Tier heißt …",
    "person": "Die Person habe ich nicht verstanden. "
    "Schreib zum Beispiel: Unser Kind heißt … · Unsere Oma heißt …, geboren am 13.02.1955",
    "shoe": "Die Schuhgröße habe ich nicht verstanden. Schreib zum Beispiel: … hat Schuhgröße 28",
    "place": "Die Adresse habe ich nicht verstanden. Schreib zum Beispiel: Unsere Straße heißt … · Wir wohnen in …",
    "institution": "Den Namen habe ich nicht verstanden. Schreib zum Beispiel: Unsere Kita heißt …",
    "practice": "Den Namen habe ich nicht verstanden. Schreib zum Beispiel: Unser Kinderarzt heißt …",
    "rhythm": "Den Takt habe ich nicht verstanden. Ich kann jede Woche, alle paar Wochen und alle paar Monate. "
    "Schreib zum Beispiel: Papiermüll jeden Mittwoch · Papiermüll alle 2 Wochen mittwochs",
    "stock": "Den Vorrat habe ich nicht verstanden. Schreib zum Beispiel: Katzenfutter: 40 Dosen, 2 am Tag",
    "note": "Was soll ich mir merken? Schreib einen Satz bis 200 Zeichen dahinter: Merke dir: …",
    "any": "Das wollte ich mir merken, habe es aber nicht verstanden. Schreib bitte eins nach dem anderen, "
    "zum Beispiel: Unser Tier heißt … · Unser Kind heißt … · Unsere Kita heißt …",
}
LETTERS_HINT = (
    "In dem Namen stecken Buchstaben aus einem anderen Alphabet, die nur so aussehen wie unsere. "
    "Tippe ihn bitte selbst noch einmal ein."
)
EVERYDAY_HINT = (
    "{word} ist auch ein Alltagswort, darum nehme ich es nicht als Namen. Stimmt der Name wirklich, schreib: {sentence}"
)
NAME_SENTENCES = {
    "self": "Ich heiße {word}",
    "partner": "Der andere Elternteil heißt {word}",
    "children": "Unser Kind heißt {word}",
    "institutions": "Unsere Kita heißt {word}",
    "animals": "Unser Tier heißt {word}",
}
WEEKDAY_HINT = "An welchem Tag? Schreib es bitte in einem Satz, zum Beispiel: {text} mittwochs"
FIRST_DAY_HINT = "Ab wann? Schreib es bitte in einem Satz, zum Beispiel: {text} ab {day}"
QUIET_HINT = "Von 23 bis 6 Uhr melde ich mich nie. Nenn mir bitte eine andere Zeit, zum Beispiel: {text}"
DAILY_USE_HINT = "Wie viel davon braucht ihr am Tag? Schreib es bitte in einem Satz, zum Beispiel: {text}, 2 am Tag"
FORGET_HINT = (
    "Was soll ich vergessen? Schreib den Namen oder die Nummer dahinter: Vergiss …\n"
    "Alles, was ich weiß, zeigt: Was weißt du?"
)

ROLE_TEXTS = {"child": "Kind", "relative": "Verwandtschaft", "other": "andere Person"}
OWN_PERSON_TEXT = "das bist du"
OTHER_PARENT_TEXT = "der andere Elternteil"
FACT_TEXTS = {
    "animal": "{name} ist ein Tier von euch.",
    "place": "{name} gehört zu eurer Adresse.",
    "institution": "Eure Einrichtung: {name}.",
    "practice": "Eure Praxis: {name}.",
    "circumstance": "Ich merke mir: {name}. Das hilft mir beim Planen.",
}
RHYTHM_TEXT = "{text}, {cadence}, zuerst am {first}. {report}"
REPORT_WEEK_TEXT = "Ich melde mich am {day} um {clock} Uhr."
REPORT_DAYS_TEXT = "Ich melde mich {days} vorher um {clock} Uhr."
REPORT_BRIEFING_TEXT = "Es steht {days} vorher im Briefing."
STOCK_TEXT = (
    "{label}: {counted} {amount}, {per_day} am Tag. Ich melde mich, bevor es knapp wird, "
    "gerechnet mit {lead} Tagen Lieferzeit und {buffer} Tagen Reserve."
)
NEVER_SENT_NOTE = " Das geht nie an Claude."

# The questions about the family (part V9). None of them can be answered with ja or nein.
QUESTION_TEXTS = {
    "self": "Wie heißt du? Am besten mit Nachnamen.",
    "partner": "Wie heißt der andere Elternteil? Gibt es keinen, schreib: keiner.",
    "children": "Wie heißen eure Kinder, und wann sind sie geboren? Schreib es so, mehrere mit Komma: … 04.05.2021",
    "institutions": "Wie heißt eure Kita oder Schule? Habt ihr keine, schreib: keine.",
    "animals": "Wie heißen eure Haustiere? Ich ersetze ihre Namen, bevor etwas an Claude geht. "
    "Habt ihr keine, schreib: keine.",
    "address": "In welcher Straße und welchem Ort wohnt ihr? Beides bleibt auf diesem Gerät. Ich brauche es nur, um es "
    "zu ersetzen, bevor etwas an Claude geht. Schreib beides, mit einem Komma dazwischen.",
    "paper": "An welchem Tag wird bei euch der Papiermüll geholt? "
    "Zum Beispiel: mittwochs, oder: alle 2 Wochen mittwochs",
    "birthday": "Wann ist {name} geboren? Zum Beispiel: 04.05.2021",
    "shoe": "Welche Schuhgröße hat {name} gerade? Dann denke ich rechtzeitig an Winter- und Sommerschuhe. "
    "Zum Beispiel: 27, oder: Fuß 168 mm",
    "food": "Welches Futter bekommt {name}, und wie viel habt ihr noch? Zum Beispiel: 40 Dosen, 2 am Tag",
    "relatives": "Wer hat noch Geburtstag, an den ich denken soll? Zum Beispiel: Oma … 13.02.1955. "
    "Sonst schreib: keiner.",
    "circumstances": "Wer springt ein, wenn ein Kind krank ist? Schreib es in einem ganzen Satz.",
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
_ONCE = " Sonst schreib: Überspringen. Ich frage nicht noch einmal."
RETURN_TEXTS = {
    "animals": "Übrigens: Eure Haustiere kenne ich noch nicht und kann ihre Namen darum nicht immer ersetzen. "
    "Wie heißen sie? Habt ihr keine, schreib: keine." + _ONCE,
    "address": "Übrigens: Eure Straße kenne ich noch nicht und kann sie darum nicht immer ersetzen. "
    "Wie heißen Straße und Ort? Schreib beides, mit einem Komma dazwischen." + _ONCE,
    "institutions": "Übrigens: Eure Kita oder Schule kenne ich noch nicht und kann den Namen darum nicht immer "
    "ersetzen. Wie heißt sie? Habt ihr keine, schreib: keine." + _ONCE,
}
HELLO_TEXT = "Hallo! Neues gilt erst nach deinem Ja. Überspringen lässt eine Frage aus, Schluss beendet."
SKIPPED_TEXT = "Gut."
LEFT_OUT_TEXTS = {
    "self": "Die Frage nach deinem Namen lasse ich aus.",
    "partner": "Die Frage nach dem anderen Elternteil lasse ich aus.",
    "children": "Die Frage nach euren Kindern lasse ich aus.",
    "institutions": "Die Frage nach Kita und Schule lasse ich aus.",
    "animals": "Die Frage nach euren Haustieren lasse ich aus.",
    "address": "Die Frage nach eurer Straße lasse ich aus.",
    "paper": "Die Frage nach dem Papiermüll lasse ich aus.",
    "birthday": "Die Frage nach dem Geburtstag von {name} lasse ich aus.",
    "shoe": "Die Frage nach der Schuhgröße von {name} lasse ich aus.",
    "food": "Die Frage nach dem Futter für {name} lasse ich aus.",
    "relatives": "Die Frage nach weiteren Geburtstagen lasse ich aus.",
    "circumstances": "Die Frage, wer bei Krankheit einspringt, lasse ich aus.",
}
STAYS_PROPOSED_TEXT = "{name} bleibt als Vorschlag offen. Später bestätigen: ja {number}"
ENDED_TEXT = "Gut, Schluss für jetzt. Schreib Fragen, wann immer du weitermachen magst."
NO_QUESTION_TEXT = "Gerade ist keine Frage offen. Schreib Fragen, dann mache ich weiter."
ALL_KNOWN_TEXT = "Das Wichtigste weiß ich jetzt."
ALL_ASKED_TEXT = "Das waren die wichtigsten Fragen."
MORE_TEXT = " Ich hätte noch {n}{about}. Schreib Fragen, wann immer du magst."
NO_MORE_TEXT = "Ich habe gerade keine Fragen mehr."
STILL_POSSIBLE_TEXT = " Was du ausgelassen hast, kannst du mir jederzeit schreiben, zum Beispiel: {sentence}"
# behind a command for a plan
NOT_KEPT_TEXT = (
    "Das habe ich nicht ausgeführt und nichts davon gespeichert. Eben ging es um einen Namen, und hier könnte einer "
    "stehen, den ich noch nicht kenne. Ab {time} Uhr geht es, versuch es dann noch einmal."
)
NOT_KEPT_WAITING_TEXT = (
    "Das habe ich nicht ausgeführt und nichts davon gespeichert. Es könnte ein Name darin stehen, den ich noch nicht "
    "kenne. "
    "Ich warte noch auf {what}. Ab {time} Uhr geht es auch ohne Antwort, versuch es dann noch einmal."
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
    "Gleich nach so einer Frage schicke ich nichts Kurzes an Claude, es könnte ein Name darin stehen. "
    "Meinst du etwas anderes, schreib es mir in zehn Minuten noch einmal."
)
RIGHT_TEXT = "\nRichtig? Antworte ja oder nein."
YES_OR_NO_TEXT = "Antworte bitte mit ja oder nein: {text} Richtig?"
OTHER_NAME_TEXT = " Stimmt der Name nicht, schreib den richtigen dahinter: Nein, …"
EVERYDAY_CORRECTION_TEXT = (
    " {word} ist auch ein Alltagswort. Ist es wirklich der Name, antworte erst nein und schreib danach: {sentence}"
)
FROM_OTHER_TEXT = "Vom anderen Elternteil: {text}"
SOMEBODY_ELSE_TEXT = "Oder ist das noch jemand? "
BEFORE_TEXT = " Bisher: {text}"
STOCK_BEFORE_TEXT = "{amount} vom {day}, {per_day} am Tag."
KNOWN_TEXT = "Das weiß ich schon: {text}"
SEVERAL_TEXT = "Das passt auf mehrere: {names}. Schreib bitte den ganzen Namen."
RULE_HINT_TEXT = "Wie heißt eure Regel? Schreib einen Satz bis 200 Zeichen dahinter: Regel: …"
RULE_KNOWN_TEXT = "Das weiß ich schon. Ab jetzt gilt es als eure Regel."
NEW_RULE_TEXT = (
    "Eure neue Regel: {text}.{note} Ich halte mich beim Planen daran, ihr könnt sie beide schon jetzt lesen. "
    "Richtig? Antworte ja oder nein."
)
OTHER_KIND_TEXT = "Das kann ich mir dazu nicht merken. Ich weiß: {text}"
WHO_IS_TEXT = "Wer ist {name}: euer Kind, verwandt, befreundet oder ein Tier?"
BIRTHDAY_TITLE = "Geburtstag von {name}"
WHO_MAY_WRITE_TEXT = (
    "Wer mir schreiben darf, legt ihr am Raspberry Pi selbst fest, nicht hier: sudo mossd add parent. "
    "Bisher geht das nur für euch Eltern."
)
FAMILY_TEXT = "Diese kenne ich:"
FAMILY_HOW_TEXT = "Neu: … gehört zur Familie. Ändern: … heißt eigentlich … Löschen: Vergiss …"
NO_FAMILY_TEXT = "Ich kenne noch niemanden von euch. Schreib mir zum Beispiel: Unser Kind heißt …"
NOBODY_TEXT = "{name} kenne ich noch nicht. Schreib mir zuerst, wer das ist, zum Beispiel: Unser Kind heißt {typed}"
TAKEN_TEXT = "{name} ist schon der andere Elternteil. Schreib bitte deinen eigenen Namen, zum Beispiel: {sentence}"
HOW_TO_TELL_TEXT = (
    "Das kann ich mir so noch nicht merken. Schreib es bitte in einem dieser Sätze, zum Beispiel:\n"
    "Unser Tier heißt …\nUnser Kind heißt …\nPapiermüll jeden Mittwoch"
)

# What moss knows, and forgetting it (`chat_known`). Stored text comes in through `quote`.
NOTHING_KNOWN_TEXT = "Dazu weiß ich nichts."  # also for what only the other parent may see
DONE_PLAN_TEXT = "Schon fertig, ansehen: zeig {number}"
NOTHING_YET_TEXT = "Noch nichts. Schreib Fragen, dann lerne ich euch kennen."
MORE_ABOUT_TEXT = "Alles mit Nummern: Was weißt du über {about}? Löschen: Vergiss … (Name oder Nummer)"
CONFIRM_TEXT = "ja {number} oder nein {number}"
CONFIRM_WORD_TEXT = "normales Wort: ja {number}, Name: nein {number}"
WHICH_TO_FORGET_TEXT = "Das passt auf mehrere: {names}. Schreib die Nummer dazu, zum Beispiel: {command}"
FORGET_TEXT = "Soll ich {name} vergessen?"
FORGET_CHANGE_TEXT = "Soll ich die Änderung an {name} vergessen? Was vorher galt, bleibt."
FORGET_WORD_TEXT = "Soll ich vergessen, was du mir zu dem Wort {name} gesagt hast?"
FORGET_REMINDER_TEXT = "Soll ich deine Erinnerung {text} vergessen?"
NEVER_AGAIN_TEXT = "Ich schlage sie dann nicht mehr vor."
GOES_ALONG_TEXT = "Das lösche ich mit: {names}."
STAYS_TEXT = "Stehen bleiben: {names}."
# always the same, without a number: some of these answers can be private ones of the other parent
WORDS_AGAIN_TEXT = "Ich vergesse dann auch, welche Wörter ihr mir als normal bestätigt habt, und frage bei Bedarf neu."
OPENED_TEXT = "Danach kann wieder an Claude gehen: {names}."
# below a `ja 14` to a change: nobody has read the question there, and the old name is gone by now
OLD_NAME_TEXT = "Der alte Name kann jetzt wieder an Claude gehen."
YES_NO_TEXT = "Antworte ja oder nein."
# No question: below it can stand one about a word, and a "ja" has to mean that one.
MEANT_TEXT = "Wenn du {name} meinst, schreib: {command}"

# A word the filter does not know, and the answer to the last line of the weekly briefing.
WORD_QUESTION_TEXT = (
    "Eine Frage noch: {word} kenne ich nicht. Ist das ein normales Wort? Antworte ja. Ist es ein Name, antworte nein."
)
# The first example has no name: nobody must think that moss takes a friend for an animal.
WHO_IS_IT_TEXT = "Wenn du magst, sag mir, wer das ist, zum Beispiel: Unsere Freundin heißt … · {sentence}"
USEFUL_THANKS_TEXT = "Danke, das merke ich mir."
NO_BRIEFING_YET_TEXT = "Danke. Ich habe dir noch kein Wochenbriefing geschickt, darum merke ich mir nichts."
