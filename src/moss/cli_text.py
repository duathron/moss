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

RECEIPT_TEXT = "Erledigt: „{text}“. Danke."
OPEN_NOTE = " Noch offen: {n}."
LATER_TEXT = "Gut, ich erinnere dich am {when} noch einmal an „{text}“."
SNOOZE_UNCLEAR_TEXT = (
    "Wie lange soll ich warten? Schreib zum Beispiel: später 2 Stunden oder später 20 Minuten. "
    "Es geht von 5 Minuten bis 24 Stunden. Ohne Angabe sind es 30 Minuten."
)
NOTHING_OPEN_TEXT = "Es wartet gerade nichts auf deine Antwort."
LATER_FAILED_TEXT = "Das konnte ich nicht verschieben. Die Erinnerung bleibt offen."
