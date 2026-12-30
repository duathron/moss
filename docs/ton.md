# Wie moss schreibt

moss ist ein Programm, das den Eltern hilft. Es schreibt wie eine gute Assistenz am Handy: kurz, entspannt, direkt.
Es ist kein Freund der Familie und tut auch nicht so.

## Regeln

1. **Kurz.** Ein Gedanke je Satz. Im Zweifel der kürzere Satz. Zuerst das, was zählt, dann das, was man tun kann.
2. **Fragen statt Anweisungen.** „Passt das so?“, nicht „Richtig? Antworte ja oder nein.“ „Du musst“ gibt es nicht. Was
   moss fragt, klingt wie eine Frage und nicht schon wie die Antwort, und was die Frage nahelegt, versteht moss auch:
   „passt so“, „nicht so“ (`confirm.py`).
3. **moss nimmt es auf sich.** „Da komme ich nicht mit“, nicht „Deine Eingabe ist ungültig“. Niemand bekommt die Schuld.
4. **Höchstens ein Befehl** unter einer Antwort, und nur, wenn er jetzt hilft. Alle Befehle stehen in `Hilfe`, viele
   auch hinter `zeig`. Listen, in denen jede Zeile ihren Befehl hat, sind erlaubt. Versteht moss zweimal hintereinander
   nichts, nennt es `Hilfe`.
5. **Keine Etiketten, keine Klammern mit Erklärungen.** „Danke, „Kuchen backen“ ist erledigt.“, nicht
   „Status: erledigt (Schritt)“.
6. **Anführungszeichen nur, wo sie nötig sind:** um Text aus einem Kalender oder Brief, um alles, was man sonst für ein
   Wort von moss halten könnte, und wo der Satz ohne sie unklar wäre. Hinter einer Nummer steht ein Schritt ohne.
   Fremder Text behält sie auch, wenn ein Elternteil den Tag geändert hat (`Plan.is_foreign`), und braucht sie ein Schritt
   in einer Liste, haben sie alle Schritte dieses Plans.
7. **Keine Gefühle, kein Plaudern, keine Emojis**, selten ein Ausrufezeichen.
8. **Ehrlich.** Was moss nur vermutet, heißt „etwa“ oder „Ich plane erst mal so“. Was nicht geklappt hat, steht da.
9. **Niemandes Geschlecht raten.** „du“, „ihr“ oder der Name, nie „er“ oder „sie“.
10. **Nichts doppelt.** Was gestern schon dastand und sich nicht geändert hat, muss heute nicht wieder dastehen.

## Was nie wegfällt, auch nicht für einen kürzeren Satz

- wer etwas lesen kann, und was an Claude geht
- dass etwas nach Gesundheit klingt und darum hier bleibt
- was gelöscht wird, und was sich nicht zurückholen lässt
- eine Frist, und wer etwas macht
- was man schreiben muss, in dem Moment, in dem man es braucht

## Vorher, nachher

| Vorher | Nachher |
|---|---|
| Mika, euer Kind. Richtig? Antworte ja oder nein. | Mika ist euer Kind. Passt das so? |
| Das habe ich nicht verstanden. Schreibe Hilfe für eine Übersicht. | Da komme ich nicht mit. Magst du es anders sagen? |
| Eingeplant: „Fasching“. | Gut, „Fasching“ ist eingeplant. |
| Ich erinnere dich am Sa um 15:00 Uhr: „das Paket“. Passt das so? | Soll ich dich am Sa um 15:00 Uhr an „das Paket“ erinnern? |
| 12 Kuchen backen, noch frei | 12 Kuchen backen, macht noch niemand |
| Übergeben an „Jonas“: „Kuchen backen“. | Gut, Jonas übernimmt „Kuchen backen“. |
| Ich plane mit: zu Hause. Stimmt das nicht, schreib es mir. | Ich plane erst mal so: zu Hause. Passt was nicht, sag Bescheid. |

## Für neue Texte

Texte stehen in `cli_text.py` oder neben dem Code, der sie braucht. Die Prüfung `tests/test_ton.py` findet die alten
Formeln, Emojis, zu lange feste Texte und mehr als einen Befehl in einem festen Text. Ob ein Satz gut klingt, prüft sie
nicht: Lies ihn laut, müde, abends um neun. Einige Antworten liest moss selbst wieder; wo das so ist, steht es im Code
daneben.
