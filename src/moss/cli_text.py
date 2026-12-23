"""Fixed German texts of the terminal channel (synthetic, no tabs)."""

HELP_TEXT = (
    "moss ist dein Familienassistent, ein Computerprogramm, kein Mensch.\n"
    "Erinnerung: Erinnere mich morgen um 15 Uhr an den Zahnarzt. Ich frage nach, du antwortest ja oder nein.\n"
    "Erledigt: Erinnerung abhaken. Später: nach 30 Minuten noch einmal, oder zum Beispiel: später 2 h.\n"
    "Pause oder Stopp: 2 Stunden keine Erinnerungen. Weiter: Pause beenden.\n"
    "Hilfe: diese Übersicht."
)
FIRST_CONTACT_TEXT = (
    "Hallo! Ich bin moss, ein Computerprogramm, kein Mensch. Ich speichere nichts ohne deine Bestätigung.\n"
)
# Owner decision 2026-12-17 (F4): said only when the model is on (`--llm ollama`): in the help and the greeting.
KI_NOTICE_TEXT = (
    "Ich verstehe deine Sätze mit einem Sprachmodell auf unserem Heimrechner. "
    "Gespeichert wird nur, was du mit ja bestätigst."
)
HELP_TEXT_LLM = HELP_TEXT + "\n" + KI_NOTICE_TEXT
FIRST_CONTACT_TEXT_LLM = FIRST_CONTACT_TEXT + KI_NOTICE_TEXT + "\n"


def help_text(llm: bool) -> str:
    return HELP_TEXT_LLM if llm else HELP_TEXT


def first_contact_text(llm: bool) -> str:
    return FIRST_CONTACT_TEXT_LLM if llm else FIRST_CONTACT_TEXT


PAUSED_TEXT = "Pause bis {until} Uhr. Bis dahin schicke ich dir keine Erinnerungen. Mit Weiter geht es sofort weiter."
PAUSE_NOTE = "Du hast Pause bis {until} Uhr. Die Erinnerung kommt erst dann."
RESUMED_TEXT = "Pause beendet. Wartende Erinnerungen schicke ich dir gleich."
NOT_PAUSED_TEXT = "Es läuft gerade keine Pause."
PAUSE_HINT_TEXT = "Wenn du eine Pause möchtest, schreibe nur: Pause"

UNKNOWN_TEXT = "Das habe ich nicht verstanden. Schreibe Hilfe für eine Übersicht."

ASK_TEXT = "Erinnerung am {when}: „{text}“\nRichtig? Antworte ja oder nein."
SAVED_TEXT = "Gespeichert. Ich erinnere dich am {when}."
DISCARDED_TEXT = "Verworfen. Es wurde nichts gespeichert."
EXPIRED_TEXT = "Das ist mehr als 10 Minuten her. Es wurde nichts gespeichert. Bitte schreib die Erinnerung noch einmal."
PAST_TEXT = "Der Zeitpunkt ist schon vorbei. Es wurde nichts gespeichert."
FAILED_TEXT = "Das konnte ich nicht speichern."
DROPPED_PREFIX = "Das war kein ja oder nein, also habe ich nichts gespeichert.\n"
NO_TIME_TEXT = "Wann soll ich dich erinnern? Schreib zum Beispiel: Erinnere mich morgen um 15 Uhr an den Zahnarzt."
NO_TEXT_TEXT = "Woran soll ich dich erinnern? Schreib zum Beispiel: Erinnere mich morgen um 15 Uhr an den Zahnarzt."

# The memory (part V3): the answers to `ja`, `nein` and `ja 14`. No text names the number: one that does not exist and
# one that belongs to the other parent read the same.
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
STEP_TEXTS = {
    "done": "Erledigt: „{text}“.",
    "move": "Verschoben: „{text}“.",
    "drop": "Gestrichen: „{text}“.",
    "assign": "Übergeben: „{text}“.",
}
PLAN_FINISHED_NOTE = " Damit ist „{title}“ fertig."
FORGOTTEN_TEXT = "Vergessen. Der Eintrag ist gelöscht."
NOT_OPEN_TEXT = "Unter dieser Nummer ist kein Vorschlag offen."
ENTRY_PAST_TEXT = "Der Termin ist schon vorbei. Ich habe nichts eingeplant."
STEP_PAST_TEXT = "Der Tag ist schon vorbei. Ich habe nichts verschoben."
ENTRY_FAILED_TEXT = "Das konnte ich nicht übernehmen. Es hat sich nichts geändert."
ENTRY_EXPIRED_PREFIX = "Das ist mehr als 10 Minuten her. "
# What did not happen, by the question that got no `ja` in time.
UNDONE_TEXTS = {
    "save": "Die Erinnerung von eben habe ich nicht gespeichert.",
    "activate": "Der Vorschlag bleibt offen.",
    "forget": "Nichts vergessen.",
    "done": "Nichts geändert.",
    "move": "Nichts geändert.",
    "drop": "Nichts geändert.",
    "assign": "Nichts geändert.",
}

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
    "Schreib zum Beispiel: Mia 04.05.2021"
)
ANSWER_HINTS = {
    "self": "Das kann ich nicht als Namen lesen. Schreib zum Beispiel: Anna Muster" + _SKIP,
    "partner": "Das kann ich nicht als Namen lesen. Schreib zum Beispiel: Jonas Muster, oder: keiner" + _SKIP,
    "children": "Das kann ich nicht als Kinder lesen. Schreib zum Beispiel: Mia 04.05.2021, Ben 12.08.2023" + _SKIP,
    "institutions": "Das kann ich nicht als Kita oder Schule lesen. "
    "Schreib zum Beispiel: Kita Sonnenschein, oder: keine" + _SKIP,
    "animals": "Das kann ich nicht als Namen eines Tieres lesen. "
    "Schreib zum Beispiel: Filou und Minka, oder: keine" + _SKIP,
    "address": "Das kann ich nicht als Straße und Ort lesen. Schreib zum Beispiel: Lange Reihe, Musterstadt" + _SKIP,
    "paper": "Das kann ich nicht als Tag lesen. "
    "Schreib zum Beispiel: mittwochs, oder: alle 2 Wochen mittwochs, oder: keiner" + _SKIP,
    "birthday": BIRTHDAY_HINT + _SKIP,
    "shoe": "Das kann ich nicht als Schuhgröße lesen. Schreib zum Beispiel: 27, oder: Fuß 168 mm" + _SKIP,
    "food": "Das kann ich nicht als Vorrat lesen. Schreib zum Beispiel: Katzenfutter: 40 Dosen, 2 am Tag" + _SKIP,
    "relatives": "Ich brauche den Namen und den Tag mit Jahr. Schreib zum Beispiel: Oma Erna 13.02.1955" + _SKIP,
    "circumstances": "Schreib es mir bitte in einem Satz, zum Beispiel: Bei uns springt selten jemand ein" + _SKIP,
}
SENTENCE_HINTS = {
    "animal": "Das Tier habe ich nicht verstanden. Schreib zum Beispiel: Filou ist unser Hund",
    "person": "Die Person habe ich nicht verstanden. "
    "Schreib zum Beispiel: Unser Kind heißt Ben · Erna ist unsere Oma, geboren am 13.02.1955",
    "shoe": "Die Schuhgröße habe ich nicht verstanden. Schreib zum Beispiel: Mia hat Schuhgröße 28",
    "place": "Die Adresse habe ich nicht verstanden. "
    "Schreib zum Beispiel: Unsere Straße heißt Lange Reihe · Wir wohnen in Musterstadt",
    "institution": "Den Namen habe ich nicht verstanden. Schreib zum Beispiel: Unsere Kita heißt Sonnenschein",
    "practice": "Den Namen habe ich nicht verstanden. Schreib zum Beispiel: Unser Kinderarzt heißt Dr. Fuchs",
    "rhythm": "Den Takt habe ich nicht verstanden. Ich kann jede Woche, alle paar Wochen und alle paar Monate. "
    "Schreib zum Beispiel: Papiermüll jeden Mittwoch · Papiermüll alle 2 Wochen mittwochs",
    "stock": "Den Vorrat habe ich nicht verstanden. Schreib zum Beispiel: Katzenfutter: 40 Dosen, 2 am Tag",
    "note": "Was soll ich mir merken? Schreib einen Satz bis 200 Zeichen, "
    "zum Beispiel: Merke dir: Bei uns springt selten jemand ein",
    "any": "Das wollte ich mir merken, habe es aber nicht verstanden. Schreib bitte eins nach dem anderen, "
    "zum Beispiel: Filou ist unser Hund · Unser Kind heißt Ben · Unsere Kita heißt Sonnenschein",
}
LETTERS_HINT = (
    "In dem Namen stecken Buchstaben aus einem anderen Alphabet, die nur so aussehen wie unsere. "
    "Tippe ihn bitte selbst noch einmal ein."
)
EVERYDAY_HINT = (
    "„{word}“ ist auch ein Alltagswort, darum nehme ich es nicht als Namen. "
    "Stimmt der Name wirklich, schreib: {sentence}"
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
    "Was soll ich vergessen? Schreib zum Beispiel: Vergiss Filou. "
    "Oder nimm die Nummer aus „Was weißt du über Filou?“, zum Beispiel: Vergiss 14"
)

ROLE_TEXTS = {"child": "Kind", "parent": "Elternteil", "relative": "Verwandtschaft", "other": "andere Person"}
OWN_PERSON_TEXT = "das bist du"
OTHER_PARENT_TEXT = "der andere Elternteil"
FACT_TEXTS = {
    "animal": "„{name}“ ist ein Tier von euch.",
    "place": "„{name}“ gehört zu eurer Adresse.",
    "institution": "Eure Einrichtung: „{name}“.",
    "practice": "Eure Praxis: „{name}“.",
    "circumstance": "Ich merke mir: „{name}“. Das hilft mir beim Planen.",
}
RHYTHM_TEXT = "{text}, {cadence}, zuerst am {first}. {report}"
REPORT_WEEK_TEXT = "Ich melde mich am {day} um {clock} Uhr."
REPORT_DAYS_TEXT = "Ich melde mich {days} Tage vorher um {clock} Uhr."
REPORT_BRIEFING_TEXT = "Es steht {days} Tage vorher im Briefing."
STOCK_TEXT = (
    "{label}: {counted} {amount}, {per_day} am Tag. Ich melde mich, bevor es knapp wird, "
    "gerechnet mit {lead} Tagen Lieferzeit und {buffer} Tagen Reserve."
)
NEVER_SENT_NOTE = " Das geht nie an Claude."
