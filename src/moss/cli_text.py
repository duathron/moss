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
