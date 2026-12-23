"""What parents type on a phone, and what moss makes of it (part V9): the wanted reading of every line.

The table was written before the reader was changed, and grew by what a look around it showed.
It holds the sentences of both gates of tasks 1 and 2. All invented.

`@topic` starts the answers to one question, `@sentence` the messages without one. Behind `=>` stands what is wanted:
entries, `none` (there is nothing of that kind), `hint` (moss shows an example, the text stays on the device) or `-`
(not for this part, the message goes on to the understanding). `/` in a message is a line break. `~` marks an accepted
misreading: before it stands what moss does, behind it what the parent means. The forms are frozen, so these stay.
"""

from datetime import date
from typing import get_args

import pytest

from moss.chat_facts import Detail, Found, Hint, answer_to, is_command, sentence
from moss.memory import Fact, Rhythm, Stock
from moss.store import Topic

TODAY = date(2027, 1, 15)  # a Friday

TABLE = """
@self
Anna muster => ich Anna Muster
Oma Erna => hint
Anna => ich Anna
anna => ich Anna
anna muster => ich Anna Muster
Anna Muster-Beispiel => ich Anna Muster-Beispiel
Ich heiße Anna => ich Anna
ich heisse anna => ich Anna
Ich bin Anna => ich Anna
ich bin die anna => ich Anna
Ich bin die Anna => ich Anna
Ich bin der Jonas => ich Jonas
ich bin der papa jonas => ich Jonas
Ich bin Jonas, der Papa => ich Jonas
Mein Name ist Anna Muster => ich Anna Muster
mein name ist anna => ich Anna
Hallo, ich bin Anna => ich Anna
Hi ich bin jonas => ich Jonas
jonas bitte => ich Jonas
Anna, danke => ich Anna
Ja, Anna => ich Anna
Anna! => ich Anna
Mein Mann heißt Jonas Muster => hint
mein Mann jonas => hint
Meine Frau Anna => hint
Sie heißt Anna => hint
er heißt jonas => hint
Das ist Jonas => hint
Jonas, mein Mann => hint
Mein Partner ist Jonas => hint
Anna und Jonas => hint
Wir heißen Muster => hint
Ich bin die Mama => hint
Mama => hint
ich => hint
Ich bin müde => hint
Ich bin die Letzte => hint
Wer will das wissen? => hint
nö => hint
Nee => hint
weiß nicht => hint
später => hint
Danke dir => hint
geheim => hint
Privat => hint
Wozu? => hint
test => hint
hä => hint
@partner
der Papa heißt Jonas => anderer Jonas
Papa Jonas => anderer Jonas
Jonas und ich => hint
Jonas => anderer Jonas
jonas muster => anderer Jonas Muster
Mein Mann heißt Jonas => anderer Jonas
mein mann jonas => anderer Jonas
Meine Frau Anna => anderer Anna
Er heißt Jonas => anderer Jonas
sie heisst anna => anderer Anna
Das ist Jonas => anderer Jonas
Der andere Elternteil heißt Jonas => anderer Jonas
Jonas bitte => anderer Jonas
Ich heiße Anna => hint
ich bin anna => hint
Ich bin die Anna => hint
Mein Name ist Anna => hint
keiner => none
Es gibt keinen => none
gibts keinen => none
nein, keiner => none
alleinerziehend => none
Ich bin alleinerziehend => none
nur ich => none
Getrennt => hint
wir sind getrennt => hint
verstorben => hint
Geheim => hint
nein => hint
nö => hint
Papa => hint
Schatz => hint
@children
noch eins unterwegs => hint
Rosa => hint ~ kind Rosa
anna rosa => kind Anna Rosa
Mia und Ben => kind Mia; kind Ben
mia und ben => kind Mia; kind Ben
Mia u Ben => kind Mia; kind Ben
Mia u. Ben => kind Mia; kind Ben
mia, ben => kind Mia; kind Ben
Mia/Ben => kind Mia; kind Ben
Mia => kind Mia
Mia 5.1.2022 => kind Mia 2022-01-05
mia 5.1.2022 ben 12.8.2024 => kind Mia 2022-01-05; kind Ben 2024-08-12
Mia 5.1.2022 und Ben 12.8.2024 => kind Mia 2022-01-05; kind Ben 2024-08-12
Mia, 5.1.2022, Ben, 12.8.2024 => kind Mia 2022-01-05; kind Ben 2024-08-12
Mia 5.1.2022/Ben 12.8.2024 => kind Mia 2022-01-05; kind Ben 2024-08-12
Mia (5.1.2022), Ben (12.8.2024) => kind Mia 2022-01-05; kind Ben 2024-08-12
Mia 5. Januar 2022 => kind Mia 2022-01-05
mia 5 januar 2022 => kind Mia 2022-01-05
Mia geb. 5.1.2022 => kind Mia 2022-01-05
Mia ist am 5.1.2022 geboren => kind Mia 2022-01-05
Unsere Kinder heißen Mia und Ben => kind Mia; kind Ben
Unsere Kinder sind Mia und Ben => kind Mia; kind Ben
Wir haben zwei Kinder, Mia und Ben => kind Mia; kind Ben
unsere tochter heißt mia => kind Mia
Unsere Tochter ist Mia => kind Mia
eine Tochter, Mia => kind Mia
Mia und Ben bitte => kind Mia; kind Ben
Nur Mia => kind Mia
mia 5.1.22 => hint
Mia 5 Jahre, Ben 2 Jahre => hint
Mia 31.2.2022 => hint
Mia, Mia => kind Mia
Mia 5.1.2022, Mia 12.8.2024 => hint
5.1.2022 => hint
keine => none
noch keine => none
nein keine => none
leider nein => none
Wir haben keine Kinder => none
nö => hint
ne => hint
Ja => hint
zwei => hint
Zwei Kinder => hint
@institutions
Kita sonnenschein => kita Kita Sonnenschein
Mia Kita Sonnenschein, Ben Schule am Park => hint
kita am park => kita Kita am Park
Kita Sonnenschein => kita Kita Sonnenschein
kita sonnenschein => kita Kita Sonnenschein
Sonnenschein => kita Sonnenschein
Unsere Kita heißt Sonnenschein => kita Kita Sonnenschein
Die Kita heißt Sonnenschein => kita Kita Sonnenschein
Unsere Kita ist die Kita Sonnenschein => kita Kita Sonnenschein
Mia geht in die Kita Sonnenschein => kita Kita Sonnenschein
Kita Sonnenschein und Grundschule am Park => kita Kita Sonnenschein; kita Grundschule am Park
Kita Sonnenschein, Musikschule Musterstadt => kita Kita Sonnenschein; kita Musikschule Musterstadt
Kita Haus der kleinen Forscher => kita Kita Haus der kleinen Forscher
Kita Die kleinen Strolche => kita Kita Die kleinen Strolche
Kita Zum guten Hirten => kita Kita Zum guten Hirten
Kita Haus für Kinder => kita Kita Haus für Kinder
kita haus der kleinen forscher => kita Kita Haus der kleinen Forscher
Kita Sonne, Mond und Sterne => kita Kita Sonne, Mond und Sterne
Kita Sonnenschein bitte => kita Kita Sonnenschein
Kita => hint
Mia: Kita Sonnenschein => hint
keine => none
Noch keine => none
haben keine => none
keine Kita => none
gibt es nicht => none
weiß ich nicht => hint
nö => hint
@animals
Filou und minka => tier Filou; tier Minka
Filou => tier Filou
filou => tier Filou
Filou und Minka => tier Filou; tier Minka
filou u minka => tier Filou; tier Minka
Filou u. Minka => tier Filou; tier Minka
Filou, Minka => tier Filou; tier Minka
Filou/Minka => tier Filou; tier Minka
Filou, Minka und Momo => tier Filou; tier Minka; tier Momo
Filou Minka => tier Filou Minka ~ tier Filou; tier Minka
ka => tier Ka ~ hint
nöö => hint
NÖÖÖ => hint
hää => hint
zwei Katzen, Filou und Minka => tier Filou; tier Minka
2 katzen: filou und minka => tier Filou; tier Minka
Ein Hund, Filou => tier Filou
Hund Filou, Katze Minka => tier Filou; tier Minka
Hund: Filou => tier Filou
Filou (Hund) => tier Filou
Filou der Kater => tier Filou
Wir haben einen Hund, der heißt Filou => tier Filou
wir haben einen hund namens filou => tier Filou
Er heißt Filou => tier Filou
Unser Hund ist Filou => tier Filou
unser hund heißt filou => tier Filou
Unser Tier heißt Nö => tier Nö
Unser Tier heißt Danke => tier Danke
Bitte Filou => tier Filou
Hallo Filou => tier Filou
Nur Filou => tier Filou
Filou bitte => tier Filou
filou, danke => tier Filou
Herr Schröder => tier Herr Schröder
Sonnе => hint
Sоnne => hint
Sonnε => hint
Соня => tier Соня
ne => hint
nee => hint
noe => hint
nö => hint
Nö! => hint
nope => hint
no => hint
neee => hint
nix => hint
jaa => hint
mhm => hint
hä => hint
Hä? => hint
lol => hint
idk => hint
kp => hint
Schatz => hint
Wozu => hint
Test => hint
Danke => hint
genau => hint
Morgen => hint
egal => hint
weiß nicht => hint
keine Ahnung => hint
Hund => hint
ein Hund => hint
wie bitte? => hint
was? => hint
müde => hint
nein => hint
keine => none
Keine! => none
nein haben wir nicht => none
haben keine => none
ne keine => none
nö, keine => none
leider nein => none
keine, zum Glück => none
Wir haben keine Haustiere => none
haben wir nicht => none
gar keine => none
keine mehr => none
@address
Lange reihe 12, musterstadt => strasse Lange Reihe; ort Musterstadt
Musterstadt, Musterweg => strasse Musterweg; ort Musterstadt
Lange Reihe 12, 12345 Musterstadt => strasse Lange Reihe; ort Musterstadt
lange reihe 12, musterstadt => strasse Lange Reihe; ort Musterstadt
lange reihe 12 musterstadt => strasse Lange Reihe; ort Musterstadt
Lange Reihe, Musterstadt => strasse Lange Reihe; ort Musterstadt
Lange Reihe 12/12345 Musterstadt => strasse Lange Reihe; ort Musterstadt
Lange Reihe Nr. 12, Musterstadt => strasse Lange Reihe; ort Musterstadt
Lange Reihe 12a in Musterstadt => strasse Lange Reihe; ort Musterstadt
12345 Musterstadt, Lange Reihe 12 => strasse Lange Reihe; ort Musterstadt
Am alten Markt 3, Musterstadt => strasse Am alten Markt; ort Musterstadt
am alten markt 3, musterstadt => strasse Am alten Markt; ort Musterstadt
Am Alten Markt 3, Musterstadt => strasse Am Alten Markt; ort Musterstadt
Straße des 17. Juni 5, Musterstadt => strasse Straße des 17. Juni; ort Musterstadt
Wir wohnen in der Langen Reihe 12 in Musterstadt => strasse Lange Reihe; ort Musterstadt
Unsere Adresse ist Lange Reihe 12, Musterstadt => strasse Lange Reihe; ort Musterstadt
Lange Reihe 12, Musterstadt bitte => strasse Lange Reihe; ort Musterstadt
lange reihe musterstadt => hint ~ strasse Lange Reihe; ort Musterstadt
Musterstadt => hint
Lange Reihe 12 => hint
sind gerade umgezogen => hint
geheim => hint
nö => hint
sag ich nicht => hint
@paper
mittwochs 14 tägl. => hint
14tg mittwochs => hint
mittwochs nur im Sommer => hint
mittwochs gerade Woche => hint
Freitag 14 tägig => takt Papiermüll 2w Fr
Freitags, alle 3 Wochen => takt Papiermüll 3w Fr
mittwochs => takt Papiermüll 1w Mi
Mittwoch => takt Papiermüll 1w Mi
mittwoch => takt Papiermüll 1w Mi
Mi => takt Papiermüll 1w Mi
am Mittwoch => takt Papiermüll 1w Mi
immer mittwochs => takt Papiermüll 1w Mi
kommt immer mittwochs => takt Papiermüll 1w Mi
jeden Mittwoch bitte => takt Papiermüll 1w Mi
wird mittwochs abgeholt => takt Papiermüll 1w Mi
mittwochs früh => takt Papiermüll 1w Mi
mittwochs morgens => takt Papiermüll 1w Mi
Der Papiermüll kommt mittwochs => takt Papiermüll 1w Mi
14-tägig mittwochs => takt Papiermüll 2w Mi
mittwochs 14-tägig => takt Papiermüll 2w Mi
14tägig mittwochs => takt Papiermüll 2w Mi
14 tägig mittwochs => takt Papiermüll 2w Mi
vierzehntägig mittwochs => takt Papiermüll 2w Mi
zweiwöchentlich mittwochs => takt Papiermüll 2w Mi
alle zwei Wochen mittwochs => takt Papiermüll 2w Mi
alle 2 wochen mittwoch => takt Papiermüll 2w Mi
mittwochs alle zwei Wochen => takt Papiermüll 2w Mi
Mittwoch, alle 14 Tage => takt Papiermüll 2w Mi
jede zweite Woche Mittwoch => takt Papiermüll 2w Mi
jede 2. Woche mittwochs => takt Papiermüll 2w Mi
jeden zweiten Mittwoch => takt Papiermüll 2w Mi
alle 4 Wochen dienstags => takt Papiermüll 4w Di
vierwöchentlich dienstags => takt Papiermüll 4w Di
alle zwei Wochen dienstags, nächstes Mal am 26.1. => takt Papiermüll 2w Di 2027-01-26
14-tägig => hint
alle zwei Wochen => hint
jeden ersten Mittwoch im Monat => hint
mittwochs, gerade Wochen => hint
im 14-Tage-Rhythmus mittwochs => hint
zweimal im Monat mittwochs => hint
mittwochs oder donnerstags => hint
montags und donnerstags => hint
fällt mittwochs aus => hint
nicht mehr mittwochs => hint
steht im Kalender => hint
keine Ahnung => hint
weiß nicht => hint
keiner => none
haben wir nicht => none
@birthday
5.1.2022 => geboren 2022-01-05
am 5.1.2022 => geboren 2022-01-05
5. Januar 2022 => geboren 2022-01-05
5 Januar 2022 => geboren 2022-01-05
5 januar 2022 => geboren 2022-01-05
05.01.2022 => geboren 2022-01-05
Mia 5.1.2022 => geboren Mia 2022-01-05
Mia ist am 5.1.2022 geboren => geboren Mia 2022-01-05
5.1.2022, danke => geboren 2022-01-05
5.1.22 => hint
5.1. => hint
im Januar => hint
31.2.2022 => hint
5.1.2035 => hint
weiß nicht => hint
nö => hint
@shoe
27 => schuh 27
Größe 27 => schuh 27
schuhgröße 27 => schuh 27
ca 27 => schuh 27
ca. 27 => schuh 27
etwa 27 => schuh 27
Mia 27 => schuh Mia 27
Mia hat 27 => schuh Mia 27
sie hat 27 => schuh 27
Mia hat Schuhgröße 27 => schuh Mia 27
27 bitte => schuh 27
Fuß 168 mm => fuss 168
fuss 16,8 cm => fuss 168
27/28 => hint
27 oder 28 => hint
2 => hint
siebenundzwanzig => hint
weiß nicht => hint
wächst ständig => hint
@food
40 Dosen, 2 am Tag => vorrat Futter (Dosen) 40 2
Katzenfutter: 40 Dosen, 2 am Tag => vorrat Katzenfutter (Dosen) 40 2
katzenfutter 40 dosen 2 am tag => vorrat Katzenfutter (Dosen) 40 2
40 Dosen, zwei pro Tag => vorrat Futter (Dosen) 40 2
40 Dosen, 2 am Tag bitte => vorrat Futter (Dosen) 40 2
3 kg, 150 g am Tag => vorrat Futter (g) 3000 150
3 Säcke, 150 g am Tag => hint
genug => hint
40 => hint
40 Dosen => hint
keins => none
nö => hint
@relatives
Oma Erna 13.2.1955 => verwandt Erna 1955-02-13
oma erna 13.2.1955 => verwandt Erna 1955-02-13
Oma Erna 13.2.1955, Opa Karl 1.3.1950 => verwandt Erna 1955-02-13; verwandt Karl 1950-03-01
Oma Erna 13.2.1955 und Opa Karl 1.3.1950 => verwandt Erna 1955-02-13; verwandt Karl 1950-03-01
Unsere Oma heißt Erna, geboren am 13.2.1955 => verwandt Erna 1955-02-13
Oma Erna => hint
Oma Erna 13.2. => hint
Oma, 13. Februar => hint
Oma Erna 13.2.1955 und noch viele => hint
keine => none
weiß nicht => hint
nö => hint
@circumstances
bin grad am kochen => umstand bin grad am kochen ~ hint
nöö danke => hint
Bei uns springt selten jemand ein => umstand Bei uns springt selten jemand ein
Meistens Oma Erna => umstand Meistens Oma Erna
Wir sind getrennt => umstand Wir sind getrennt
Ich arbeite nachts => umstand Ich arbeite nachts
oma hilft oft => umstand oma hilft oft
weiß nicht => hint
weiß ich nicht => hint
mach ich später => hint
frag mich später => hint
frag später => hint
keine Zeit gerade => hint
muss ich überlegen => hint
sag ich dir morgen => hint
Was meinst du damit => hint
Was meinst du damit? => hint
Danke dir => hint
gute Nacht moss => hint
nö => hint
keine Ahnung => hint
hä was => hint
keiner => none
@sentence
wir wohnen total ruhig, nähe musterstadt => -
unsere adresse ist falsch, bald neu => -
wir wohnen ländlich, viel platz => -
wir wohnen sehr ruhig, fast ländlich => -
Unser Hund Welpe => -
Papiermüll mittwochs 14 tägl. => hint
Papiermüll 14tg mittwochs => hint
Papiermüll mittwochs selten => hint
Papiermüll mittwochs in geraden Wochen => hint
Papiermüll mittwochs gerade Woche => hint
Unser hund heißt filou => tier Filou
Unser hund ist filou => tier Filou
Mia geht in die kita sonnenschein => kita Kita Sonnenschein
Wir haben eine Katze, die Minka heißt => tier Minka
Unser Hund heißt Filou, 3 Jahre => hint
Unser Baby heißt Ben und ist da => hint
Unsere Straße ist laut => -
Unser Kind ist fit => -
unser hund impfung => -
zweitägiger Ausflug => -
Papiermüll mit 14-tägiger Abfuhr mittwochs => hint
Schwimmen freitags beendet => -
Turnen montags um 16 Uhr => takt Turnen um 16 Uhr 1w Mo
Turnen jeden 2. und 4. Montag => hint
Unser Hund ist Filou => tier Filou
unser hund ist filou => tier Filou
Filou ist unser Hund => tier Filou
filou ist unser hund => tier Filou
Unsere Katze ist Minka => tier Minka
unsere katze ist minka => tier Minka
Unsere Katzen sind Filou und Minka => tier Filou; tier Minka
Unsere Kita ist Sonnenschein => kita Kita Sonnenschein
unsere kita ist sonnenschein => kita Kita Sonnenschein
Unsere Kita ist die Kita Sonnenschein => kita Kita Sonnenschein
Unser Kinderarzt ist Dr. Fuchs => praxis Dr. Fuchs
unser kinderarzt ist dr. fuchs => praxis Dr. Fuchs
Unsere Oma ist Erna => verwandt Erna
unsere oma ist erna => verwandt Erna
Unsere Tochter ist Mia => kind Mia
unsere tochter ist mia => kind Mia
Unsere Kinder sind Mia und Ben => kind Mia; kind Ben
Mein Mann ist Jonas => anderer Jonas
Unsere Straße ist die Lange Reihe => strasse Lange Reihe
Unser Wohnort ist Musterstadt => ort Musterstadt
unser hund filou => tier Filou
unsere katze minka => tier Minka
unser sohn ben => kind Ben
Unser Hund Filou => tier Filou
unser hund heist filou => tier Filou
Mein Name ist Anna Muster => ich Anna Muster
Ich bin die Anna => ich Anna
ich bin der jonas => ich Jonas
ich heiße jonas => ich Jonas
Wir haben einen Hund, der heißt Filou => tier Filou
wir haben einen hund der heißt filou => tier Filou
Wir haben einen Hund, er heißt Filou => tier Filou
Wir haben einen neuen Hund namens Filou => tier Filou
Wir haben jetzt eine Katze: Minka => tier Minka
Wir haben zwei Katzen, Filou und Minka => tier Filou; tier Minka
Wir haben eine Tochter, sie heißt Mia => kind Mia
Unser neuer Hund ist da und heißt Filou => tier Filou
mia geht in die kita sonnenschein => kita Kita Sonnenschein
Mia geht in die Kita Haus der kleinen Forscher => kita Kita Haus der kleinen Forscher
Mia geht in die Kita Die kleinen Strolche => kita Kita Die kleinen Strolche
Mia geht seit August in die Kita Sonnenschein => kita Kita Sonnenschein
Mia ist in der Kita Sonnenschein => kita Kita Sonnenschein
Unsere Kita heißt Haus der kleinen Forscher => kita Kita Haus der kleinen Forscher
Unsere Straße heißt Am alten Markt => strasse Am alten Markt
Wir wohnen am alten Markt 3 => strasse Am alten Markt
Wir wohnen in der langen Reihe 12 => strasse Lange Reihe
Wir wohnen in der Birken Allee 4 => strasse Birken Allee
wir wohnen in musterstadt => ort Musterstadt
mia hat am 5.1.2022 geburtstag => geboren Mia 2022-01-05
mia hat schuhgröße 28 => schuh Mia 28
Hallo, unser Hund heißt Filou => tier Filou
Unser Hund heißt Filou, danke => tier Filou
Bitte merken: Papiermüll jeden Mittwoch => takt Papiermüll 1w Mi
Unser Hund heißt Filou und unsere Kita heißt Sonnenschein => tier Filou; kita Kita Sonnenschein
Ich heiße Jonas. Unser Hund heißt Filou => ich Jonas; tier Filou
unser hund heißt filou, unsere katze heißt minka => tier Filou; tier Minka
Unser Hund heißt Sonnе => hint
Unser Kind ist Linkshänder => hint
Papiermüll 14-tägig mittwochs => takt Papiermüll 2w Mi
papiermüll 14 tägig mittwochs => takt Papiermüll 2w Mi
Papiermüll zweiwöchentlich mittwochs => takt Papiermüll 2w Mi
Papiermüll jede zweite Woche mittwochs => takt Papiermüll 2w Mi
Gelber Sack 14 tägig montags => takt Gelber Sack 2w Mo
Gelber Sack alle zwei Wochen montags => takt Gelber Sack 2w Mo
Papiermüll mittwochs früh => takt Papiermüll 1w Mi
Papiermüll jeden Mittwoch bitte => takt Papiermüll 1w Mi
Bitte Papiermüll jeden Mittwoch => takt Papiermüll 1w Mi
papiermüll jeden mittwoch => takt Papiermüll 1w Mi
Papiermüll 14-tägig => hint
Papiermüll zweimal im Monat mittwochs => hint
Papiermüll im 14-Tage-Rhythmus mittwochs => hint
Papiermüll abwechselnd mittwochs => hint
Zahnarzt alle 6 Monate ab 1.3.2027 => takt Zahnarzt 6m 2027-03-01
katzenfutter: 40 dosen, 2 am tag => vorrat Katzenfutter (Dosen) 40 2
Papiermüll fällt jeden Mittwoch aus => -
Turnen fällt freitags aus => -
Papiermüll jeden Mittwoch löschen => -
Lösche Papiermüll jeden Mittwoch => -
Stopp Papiermüll jeden Mittwoch => -
Schluss mit Papiermüll jeden Mittwoch => -
Papiermüll nicht mehr mittwochs => -
Unser Kind ist krank => -
unser hund ist krank => -
unser hund ist weg => -
Unser Hund ist süß => -
Unser Hund ist Samstag dran => -
unsere kita ist zu => -
Unsere Kita ist geschlossen => -
Unsere Straße ist gesperrt => -
Unsere Oma ist da => -
unsere oma ist morgen da => -
unser hund bellt => -
unser hund muss zum tierarzt => -
Unsere Kinder sind müde => -
Ich bin die Letzte => -
ich bin die letzte => -
Ich bin der Chef => -
Ich bin müde => -
Ich bin gleich da => -
Ich bin Vegetarier => -
Ich bin die Mama => -
Ich bin morgen in Musterstadt => -
Wir haben einen Hund => -
Wir haben einen Hund gesehen => -
Wir haben einen Termin, der heißt Elternabend => -
Wir haben morgen Schule => -
mia geht in die kita spielen => -
mia geht gerne in die kita => -
Mia geht in die Kita und bleibt bis Mittag => -
Mia ist in der Kita krank geworden => -
Oma ist unsere Rettung => -
Mama ist meine Heldin => -
Die Kita heißt uns willkommen => -
Das passiert jede Woche => -
Bis montags => -
Endlich freitags => -
Super, freitags frei => -
dazu 14: Kuchen jeden Freitag => -
dazu 14: 8 Flaschen, 2 am Tag => -
notiz: immer freitags => -
Notiz 14: Unser Hund heißt Filou => -
a: freitags => -
b: immer samstags => -
folgetermin 18 alle 6 Monate => -
streiche 37 => -
gemeinsam 17 => -
Mein Mann holt Mia ab => -
Wann ist Papiermüll? => -
nö => -
Danke dir => -
"""


def rows() -> list[tuple[str, str, str]]:
    found, topic = [], ""
    for line in TABLE.strip().splitlines():
        if line.startswith("@"):
            topic = line[1:]
            continue
        text, _, want = line.partition(" => ")
        want, _, meant = want.partition(" ~ ")
        assert topic and want and want != meant, line
        found.append((topic, text, want))
    return found


WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def shown(read: Found, content: object) -> str:
    """One entry in the short form of the table."""
    if isinstance(content, Rhythm):
        cadence = f"takt {content.text} {content.every}{content.unit[0]}"
        if content.unit == "month":
            return f"{cadence} {content.first_on}"
        first = content.first_on
        late = "" if (first - TODAY).days <= 7 else f" {first}"
        return f"{cadence} {WEEKDAYS[first.weekday()]}{late}"
    if isinstance(content, Stock):
        return f"vorrat {content.label} {content.amount // 100} {content.per_day // 100}"
    if isinstance(content, Detail):
        name = f"{content.name} " if content.name else ""
        if content.born_on:
            return f"geboren {name}{content.born_on}"
        return f"schuh {name}{content.shoe_size}" if content.shoe_size else f"fuss {name}{content.foot_length_mm}"
    assert isinstance(content, Fact)
    kind = {"animal": "tier", "institution": "kita", "practice": "praxis", "circumstance": "umstand"}.get(content.kind)
    if content.kind == "place":
        kind = "strasse" if content is read.street else "ort"
    if content.kind == "person":
        roles = {"child": "kind", "relative": "verwandt", "other": "andere", "parent": "anderer"}
        kind = "ich" if content is read.own else roles[content.role or "other"]
    return f"{kind} {content.name}" + (f" {content.born_on}" if content.born_on else "")


@pytest.mark.parametrize(("topic", "text", "want"), rows())
def test_the_wanted_reading(topic: str, text: str, want: str) -> None:
    typed = text.replace("/", "\n")
    if topic == "sentence":
        read = sentence(typed, TODAY)
        assert is_command(typed) is (want != "-")
    else:
        read = answer_to(topic, typed, TODAY)
    got = "-" if read is None else "hint" if isinstance(read, Hint) else read
    if isinstance(read, Found):
        got = "; ".join(shown(read, content) for content in read.contents)
        assert read.own is None or read.own in read.contents
    assert got == want


def test_the_table_is_large_and_asks_every_question() -> None:
    table = rows()
    assert len(table) >= 300 and len({(topic, text) for topic, text, _ in table}) == len(table)
    assert {topic for topic, _, _ in table} == {*get_args(Topic.__value__), "sentence"}
