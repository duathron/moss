# Wie moss schreibt

moss ist ein Programm, das den Eltern hilft. Es schreibt wie eine gute Assistenz am Handy: kurz, entspannt, direkt.
Es ist kein Freund der Familie und tut auch nicht so.

## Regeln

1. **Kurz.** Ein Gedanke je Satz. Im Zweifel der kürzere Satz. Zuerst das, was zählt, dann das, was man tun kann.
2. **Fragen statt Anweisungen.** „Passt das so?“, nicht „Richtig? Antworte ja oder nein.“ „Du musst“ gibt es nicht. Was
   moss fragt, klingt wie eine Frage und nicht schon wie die Antwort, und was die Frage nahelegt, versteht moss auch:
   „passt so“, „nicht so“ (`confirm.py`).
3. **moss nimmt es auf sich.** „Da komme ich nicht mit“, nicht „Deine Eingabe ist ungültig“. Niemand bekommt die Schuld.
4. **Höchstens ein Befehl** unter einer Antwort, und nur, wenn er jetzt hilft. Alle Befehle stehen in `Hilfe alles`, viele
   auch hinter `zeig`. Listen, in denen jede Zeile ihren Befehl hat, sind erlaubt. Versteht moss zweimal hintereinander
   nichts, nennt es `Hilfe`.
5. **Keine Etiketten, keine Klammern mit Erklärungen.** „Danke, „Kuchen backen“ ist erledigt.“, nicht
   „Status: erledigt (Schritt)“. In Klammern steht am Ende nur die Nummer, mit der man antwortet.
6. **Anführungszeichen nur, wo sie nötig sind.** Im Satz stehen sie um Text aus einem Kalender oder Brief
   (`chat_plans.in_a_sentence`, auch wenn ein Elternteil den Tag geändert hat: `Plan.is_foreign`). In einer Liste unter
   einer Überschrift stehen Termine, Pläne und Schritte ohne, auch fremde (`unmarked`, `in_a_list`). Überall behält sie,
   was man für ein Wort oder eine Nummer von moss halten könnte („Zahnarzt (12)“, „Schreib: ja 3“). Braucht sie ein
   Schritt in einer Liste, haben sie alle Schritte dieses Plans.
7. **Keine Gefühle, kein Plaudern, keine Emojis**, selten ein Ausrufezeichen.
8. **Ehrlich.** Was moss nur vermutet, heißt „etwa“ oder „Ich plane erst mal so“. Was nicht geklappt hat, steht da.
9. **Niemandes Geschlecht raten.** „du“, „ihr“ oder der Name, nie „er“ oder „sie“.
10. **Nichts doppelt.** Was gestern schon dastand und sich nicht geändert hat, muss heute nicht wieder dastehen.

## Aufbau einer längeren Nachricht

Eine kurze Antwort bleibt ein Satz. Hat eine Nachricht Teile oder mehr als etwa vier Zeilen, baut `structure.py` sie:

- Jeder Teil hat eine fette Überschrift und darunter Punkte, dazwischen steht eine leere Zeile.
- Die Woche geht nach Tagen. Der Tag steht einmal oben, Termine mit Uhrzeit zuerst.
- Was eine Antwort braucht, steht in einem eigenen Teil: „Das braucht euch noch“. Eine Zeile nennt, wer etwas macht.
  Steht dort niemand, macht es noch niemand, und eine Frage fragt nach allen zusammen.
- Die Nummer steht hinten in Klammern. Nur in einer Auswahl steht sie vorn.
- Höchstens ein Hinweis, ganz unten und kursiv. Er darf zwei oder drei Wege nennen. Eine Frage bleibt ganz unten.
- Fett und kursiv stehen neben dem Text, nie als Zeichen darin. Ein fremder Titel bleibt eine Zeile und kann darum keine
  Überschrift, keinen Punkt und keinen Hinweis machen.

```
**Mittwoch, 20.01.**
• 09:30 Zahnarzt Mika
• Ort und Uhrzeit festlegen, Kindergeburtstag (12)

**Das braucht euch noch**
• Wer übernimmt 12? Zum Beispiel: ich 12 oder Jonas 12
```

## Was nie wegfällt, auch nicht für einen kürzeren Satz

- wer etwas lesen kann, und was an Claude geht
- dass etwas hier bleibt. „Klingt nach Gesundheit“ nur, wenn die Wortlisten es sagen. Das kleine Modell sagt nicht, warum:
  „Das könnte um Gesundheit oder Betreuung gehen, darum schicke ich es nicht an Claude“, und die Frage, ob Claude es
  trotzdem lesen soll
- dass nichts notiert ist. „Es bleibt hier“ allein klingt, als hätte moss es sich gemerkt.
  Wartet schon etwas anderes auf ein Ja, steht statt der Frage der Befehl „frag Claude“: Ein Ja meint nie zweierlei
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
| 12 „Kuchen backen“, macht noch niemand | Kuchen backen (12), und einmal für alle: Wer übernimmt 12 und 14? Zum Beispiel: ich 12 oder Jonas 14 |
| Übergeben an „Jonas“: „Kuchen backen“. | Gut, Jonas übernimmt „Kuchen backen“. |
| Ich plane mit: zu Hause. Stimmt das nicht, schreib es mir. | Ich plane erst mal so: zu Hause. Passt was nicht, sag Bescheid. |

## Für neue Texte

Texte stehen in `cli_text.py` oder neben dem Code, der sie braucht. Die Prüfung `tests/test_ton.py` findet die alten
Formeln, Emojis, zu lange feste Texte und mehr als einen Befehl in einem festen Text. Ob ein Satz gut klingt, prüft sie
nicht: Lies ihn laut, müde, abends um neun. Einige Antworten liest moss selbst wieder; wo das so ist, steht es im Code
daneben.
