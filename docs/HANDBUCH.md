# Handbuch

Inhalt:

1. [Das Fenster](#1-das-fenster)
2. [Stickdateien ansehen](#2-stickdateien-ansehen)
3. [Bilder umwandeln](#3-bilder-umwandeln)
4. [Applikationen](#4-applikationen)
5. [Monogramme und Schriftzüge](#5-monogramme-und-schriftzüge)
6. [Bearbeiten](#6-bearbeiten)
7. [Prüfen](#7-prüfen)
8. [Für die Maschine speichern](#8-für-die-maschine-speichern)
9. [Befehlszeile](#9-befehlszeile)
10. [Fragen und Probleme](#10-fragen-und-probleme)

---

## 1. Das Fenster

![Hauptfenster](images/hauptfenster.png)

- **Links** stehen alle Teile des Motivs, von oben nach unten in der Reihenfolge, in der sie gestickt werden.
  Das Auge blendet Teile aus, ausgeblendete Teile werden nicht gestickt.
- **In der Mitte** liegt der Rahmen mit dem Motiv. Das Raster hat einen Abstand von 10 mm.
- **Rechts oben** stehen die Eigenschaften der ausgewählten Teile. Ist nichts ausgewählt, stehen dort Name,
  Rahmen und Stoff des Motivs.
- **Rechts unten** stehen Größe, Stichzahl, Dauer, Hinweise und die Farbfolge.

Der **Stoff** bestimmt, wie dicht gestickt wird, wie viel Unterlage darunter liegt und wie stark der Verzug
ausgeglichen wird. Er sollte deshalb zum echten Stoff passen. Die Werte für Baumwolle, T-Shirt und Fleece
stammen aus der Dokumentation eines Fachprogramms, die übrigen sind Startwerte zum Ausprobieren.

## 2. Stickdateien ansehen

**Datei > Öffnen** liest JEF, JEF+, DST, eigene Projekte (`.vemb`) und Bilder. Dateien lassen sich auch in das
Fenster ziehen. **Datei > Übersicht eines Ordners** zeigt alle Stickdateien eines Ordners als Vorschau.

DST-Dateien enthalten keine Farben. Die Anwendung vergibt dafür eigene, die sich rechts ändern lassen.

![Simulation](images/simulation.png)

Die **Simulation** unten zeigt, wie das Motiv entsteht. Der Schieberegler enthält die Garnfarben in ihrer
Reihenfolge. 1x entspricht der Maschine bei 600 Stichen pro Minute.

Die Werkzeugleiste blendet Sprungfäden, Einstichpunkte und das Raster ein oder aus. Ohne "Realistische
Fäden" erscheinen dünne Linien, was bei genauer Betrachtung einzelner Stiche hilft.

## 3. Bilder umwandeln

![Bild umwandeln](images/bild-umwandeln.png)

Die Reiter über der Vorschau zeigen die fertigen Stiche, die erkannten Farbflächen und das ursprüngliche Bild.

### Flächen: Logos, Cliparts, Grafiken

- **Anzahl der Farben:** "Automatisch" passt meistens. Zerfällt das Bild in zu viele ähnliche Farben, hilft
  eine feste Zahl.
- **Glättung** beruhigt unsaubere Ränder, etwa bei stark komprimierten JPG-Bildern.
- **Kleinste Fläche** gilt für jede zusammenhängende Farbfläche in der gewählten Stickgröße.
  Der Standard ist 1,5 mm². Fehlen kleine Akzente, probiere einen kleineren Wert und vergleiche
  die Reiter **Bild** und **Farben**. Liegen alle Flächen unter dem Grenzwert, bleibt die Vorschau leer.
- **Farbliste:** Jede Farbe lässt sich sticken, als Applikation ausführen oder weglassen. Der Hintergrund ist
  schon auf "Weglassen" gestellt. Vorgeschlagen wird das ähnlichste Garn der Janome-Farbkarte.

Breite Flächen werden zu Füllstich, schmale zu Satin, sehr dünne zu einer Linie. Benachbarte Flächen
überlappen ein wenig, damit beim Sticken keine Lücken entstehen.

### Linien: Strichzeichnungen

- **Weniger oder mehr Linien** bestimmt, wie dunkel ein Strich sein muss.
- **Laufstich** folgt der Mitte jeder Linie, in einem bis drei Durchgängen.
- **Satin** stickt die Linien in fester Breite oder so breit wie im Bild.

### Welche Bilder sich eignen

Gut sind klare Farbflächen, wenige Farben und deutliche Ränder. SVG-Dateien liefern die besten Ergebnisse,
bei Pixelbildern sollten es mindestens etwa 600 Pixel Breite sein. Fotos und Farbverläufe sind nicht vorgesehen.
Details unter etwa 1 mm lassen sich nicht sticken.

## 4. Applikationen

Statt eine Fläche auszusticken, wird ein Stück Stoff aufgenäht. Das spart Stiche und bleibt weich. Im Dialog
**Bild umwandeln** dafür **Applikation: große Flächen aus Stoff** wählen. Kleine Details werden weiterhin
gestickt. In der Farbliste lässt sich das für jede Farbe ändern.

Je Stoffstück stickt die Maschine drei Schritte und hält dazwischen an:

| Schritt | Die Maschine stickt | Danach |
| --- | --- | --- |
| 1 | Platzierungslinie | Stoff so auflegen, dass die Linie ganz bedeckt ist |
| 2 | Heftlinie, zweimal herum | Überstehenden Stoff knapp neben der Naht abschneiden, ohne die Arbeit auszuspannen |
| 3 | Abdecknaht über die Kante | - |

> **Wichtig:** Die Maschine hält nur bei einem Farbwechsel an. Deshalb haben die Hilfslinien absichtlich eine
> andere Farbe, meist Blau und Rot. Das Garn muss dafür nicht gewechselt werden. Der **Einfarbmodus** der
> Maschine muss aus sein, sonst stickt sie ohne Halt durch.

Der **Ablaufplan** (Klemmbrett in der Werkzeugleiste) listet alle Farben mit den Handgriffen dazu auf. Er lässt
sich drucken oder als PDF speichern:

![Ablaufplan](images/ablaufplan.png)

**Mehrere Lagen:** Untere Stoffe reichen ein Stück unter die oberen. Wo ein oberer Stoff die Kante verdeckt,
entfällt die Abdecknaht der unteren. Beides wird neu berechnet, wenn sich Lage oder Reihenfolge ändert.

**Kante:** Zur Wahl stehen dichter Satin, offener Zickzack, Langettenstich und ein einfacher Dreifachstich, bei
dem die Stoffkante sichtbar bleibt.

**Zugeschnittener Stoff:** Wer die Teile vorher zuschneidet, schaltet "Zum Zuschneiden des Stoffs anhalten"
aus. Die Umrisse dafür speichert **Datei > Schnittvorlage** in Originalgröße als SVG, zum Ausdrucken (Maßstab
100 %) oder für einen Schneideplotter. Beim Aufzeichnen auf Bügelvlies müssen die Formen gespiegelt sein,
danach fragt die Anwendung.

## 5. Monogramme und Schriftzüge

![Monogramm](images/monogramm.png)

| Anordnung | Buchstaben | |
| --- | --- | --- |
| Text in einer Zeile | beliebig | Namen und kurze Texte |
| Text im Bogen | beliebig | oben oder unten an einem Kreis |
| Klassisch, Mitte größer | 3 | der Nachname steht traditionell in der Mitte |
| Als Kreis oder Raute | 3 | die Buchstaben füllen zusammen die Form |
| Überlappend | 2 bis 3 | mit schmalem Spalt, damit nichts doppelt gestickt wird |

- **Schriften:** Elf Schriften sind dabei, die Schriften des Computers lassen sich zuschalten. Schreibschriften
  werden zusammenhängend gestickt.
- **Stichart:** "Automatisch" nimmt Satin und bei sehr breiten Strichen Füllstich mit Satinrand. Als
  "Applikation" werden die Buchstaben aus Stoff.
- **Größe:** Unter etwa 5 mm Höhe werden Buchstaben unleserlich, besonders mit Serifen.

Zum Ändern das Monogramm doppelt anklicken, oder rechts **Monogramm bearbeiten** wählen. Lage, Größe und
Farben bleiben erhalten.

## 6. Bearbeiten

| Aktion | Bedienung |
| --- | --- |
| Teil mit seiner Gruppe auswählen | Klick |
| Einzelnes Teil auswählen | Doppelklick, oder Klick in der Liste links |
| Mehrere auswählen | Umschalt oder Strg und Klick, oder einen Rahmen aufziehen |
| Verschieben | Ziehen oder Pfeiltasten (1 mm, mit Umschalt 10 mm, mit Alt 0,1 mm) |
| Größe ändern | An Ecken oder Seiten ziehen, oder rechts Zahlen eingeben |
| Um 90 Grad drehen | Strg und R nach rechts, Strg und L nach links, oder die beiden Knöpfe in der Werkzeugleiste, die in einem schmalen Fenster ausgeblendet sind. Ohne Auswahl dreht sich das ganze Motiv |
| Frei drehen | Am Kreis über dem Teil ziehen, mit Umschalt in Schritten von 15 Grad |
| Reihenfolge ändern | In der Liste ziehen, oder Strg und Pfeil hoch oder runter |
| Ansicht | Mausrad vergrößert, Leertaste oder mittlere Maustaste verschiebt |

Beim Verschieben rastet das Teil in der Rahmenmitte ein, mit gedrückter Alt-Taste nicht.

Die wichtigsten **Sticheinstellungen**. "Automatisch" übernimmt den Wert des Stoffs:

| Einstellung | Wirkung |
| --- | --- |
| Reihenabstand, Satinabstand | Kleiner heißt dichter. Zu dicht wird steif und kann den Faden reißen lassen |
| Stichrichtung | Winkel der Füllstiche, 0 Grad ist waagerecht |
| Verzugsausgleich | Verbreitert die Form, weil der Faden den Stoff zusammenzieht |
| Unterlage | Stiche unter der Fläche, die den Stoff festigen. Dehnbare Stoffe brauchen mehr |

Beim Ändern der Größe berechnet die Anwendung die Stiche neu, die Dichte bleibt also richtig. Das gilt **nicht**
für geöffnete JEF- und DST-Dateien, die nur fertige Stiche enthalten. Sie sollten höchstens um zehn Prozent
verändert werden.

**Speichern** legt ein Projekt (`.vemb`) an, in dem alles änderbar bleibt. Die Datei für die Maschine ist etwas
anderes, siehe Abschnitt 8.

## 7. Prüfen

Rechts unten stehen Hinweise zum Motiv. Ein Klick zeigt die Stelle.

| Hinweis | Was hilft |
| --- | --- |
| Passt nicht in den Rahmen | Größeren Rahmen wählen oder das Motiv verkleinern |
| Mehr als 200.000 Stiche | Die Maschine nimmt das Motiv nicht an, es muss aufgeteilt werden |
| Lange Stiche | Satin schmaler machen oder als Füllstich ausführen |
| Sehr dichte Stellen | Weniger Lagen übereinander, größerer Abstand, weniger Unterlage |
| Schmales Stoffstück | Diese Farbe lieber sticken |

## 8. Für die Maschine speichern

**Format:** JEF ist für die Memory Craft 550E die erste Wahl, weil es die Garnfarben enthält. DST kann sie
laut Anleitung ebenfalls lesen, zeigt dann aber eigene Farben an.
Ein Stopp mit demselben Garn erscheint in DST als Farbwechsel. An diesen Stellen kann
das bisherige Garn eingefädelt bleiben. Der Ablaufplan des ursprünglichen Projekts zeigt die Garnfolge.

**USB-Stick:** Steckt ein Stick, erscheint er in der Liste **Ort**. Die Datei landet dann im Ordner `EMB/Embf`,
in dem die Maschine sucht. Der Stick muss mit FAT16 oder FAT32 formatiert sein. Janome empfiehlt, ihn einmal in
der Maschine zu formatieren, dabei wird sein Inhalt gelöscht. Dateinamen werden auf einfache Buchstaben
umgestellt, aus "Grüße" wird "Gruesse".

**Sprungfäden abschneiden** schreibt Schnittbefehle in die Datei. Unabhängig davon schneidet die Maschine
Sprungfäden ab einer einstellbaren Länge selbst ab, ab Werk 3 mm.

### Der Rahmen RE36b

Eine JEF-Datei nennt den Rahmen als Nummer. Janome veröffentlicht diese Nummern nicht. Die Anwendung kennt sie
für SQ14b, RE20b, SQ20b und RE28b, aber nicht für den RE36b (200 x 360 mm). Mit einer falschen Nummer zeigt die
Maschine die Datei möglicherweise nicht an. Das betrifft Motive, die ein größeres Stickfeld als
200 x 280 mm benötigen. Bleibt die Position beim Export erhalten, kann auch ein kleines Motiv am
Rand des Rahmens ein größeres Stickfeld brauchen.

Die Nummer lässt sich aus einer vorhandenen Datei lesen:

1. An der Maschine ein Motiv für den RE36b auf den USB-Stick speichern. Laut Janome entsteht dabei zum Beispiel
   an der 500E eine JEF+-Datei, für die 550E ist das nicht geprüft. Eine gekaufte JEF-Datei, die für genau diesen
   Rahmen erstellt wurde, geht auch.
2. **Extras > Einstellungen** öffnen, den Rahmen auswählen, **Aus einer Datei lesen** anklicken.
3. Ab jetzt schreibt die Anwendung diese Nummer.

Fehlt die Nummer und benötigt das Motiv den RE36b, schreibt die Anwendung den Platzhalter
`65535` in die JEF-Datei. Diesen Wert übernimmt sie beim Einlesen nicht als Rahmennummer.
Bis die Nummer feststeht, lässt sich das Motiv als DST speichern. Dieses Format kennt keine Rahmennummer.

Die Nummern für SQ14b und RE28b stammen aus Dateien von Janome und einem Partner. An einer Maschine geprüft sind sie
noch nicht. Erscheint ein Motiv dafür nicht in der Liste, hilft derselbe Weg: Eine gelesene Nummer hat Vorrang.

## 9. Befehlszeile

| Befehl | Aufgabe |
| --- | --- |
| `info` | Größe, Stiche und Farben anzeigen, mit `--json` für andere Programme |
| `check` | Probleme suchen. Der Rückgabewert ist 1, wenn es Fehler gibt |
| `convert` | Stickdateien und Projekte umwandeln |
| `picture` | Bild in Stickerei oder Applikation umwandeln |
| `monogram` | Monogramm oder Schriftzug erstellen |
| `list` | Rahmen, Stoffe, Garne oder Schriften auflisten |

Bei `picture` legt `--min-area` die kleinste Fläche in mm² fest. Ohne Angabe gelten 1,5 mm² für
Farbflächen und 0,6 mm² für Strichzeichnungen (`--lines`). Mit `--min-area 0` schaltest du den
Flächenfilter aus. Bleibt nichts zum Sticken übrig, endet der Befehl mit Rückgabewert 1 und
schreibt keine Ausgabedatei.

Beim Export zentriert die Anwendung das Motiv. Mit `--no-centre` bleibt die Position erhalten.
`check` prüft bei JEF und JEF+ die gespeicherte Position im angegebenen Rahmen. Lässt sich die
Rahmennummer keiner eindeutigen Größe zuordnen, sucht die Anwendung einen passenden Rahmen.
Bei DST zählt die Motivgröße. Beginnt die Datei nicht in der Mitte des Motivs und passt es deshalb
vielleicht in keinen Rahmen, erscheint ein Hinweis. Mit `--hoop` gibst du den Rahmen für die Prüfung selbst vor,
etwa mit `vibe-embroidery-cli check motiv.jef --hoop RE20b`.

Für den JEF-Code 4 sind zwei Rahmengrößen beschrieben. Wenn die gespeicherte Position mehr
als 200 mm Breite erfordert, prüft `check` mit 230 × 200 mm und weist darauf hin, dass das
Motiv für den SQ20b der MC 550E zu breit ist. Passt das Motiv in keinen der beiden Rahmen,
berücksichtigt `check` auch Rahmen, für die du den Code 4 selbst eingelesen hast. Der Hinweis
zum SQ20b bleibt erhalten. Mit `--hoop SQ20b` gilt stets die Grenze von 200 × 200 mm.

Die Endung der Ausgabedatei bestimmt, was entsteht. Mehrere Ausgaben auf einmal sind möglich:

| Endung | Inhalt |
| --- | --- |
| `.jef`, `.dst` | Datei für die Maschine |
| `.vemb` | Projekt, das sich weiter bearbeiten lässt |
| `.png` | Bild des Motivs |
| `.pdf` | Ablaufplan |
| `.svg` | Schnittvorlage für Applikationen |

Alle DST-Dateien eines Ordners umwandeln (Bash):

```bash
for file in *.dst; do vibe-embroidery-cli convert "${file}" "${file%.dst}.jef"; done
```

## 10. Fragen und Probleme

**Die Maschine zeigt die Datei nicht an.** Liegt sie im Ordner `EMB/Embf`? Ist der Stick mit FAT32
formatiert? Ist das Motiv größer als 200 x 200 mm, siehe Abschnitt 8. Zum Vergleich dasselbe Motiv als DST speichern.

**Die Farben an der Maschine stimmen nicht.** Bei DST ist das normal. Bei JEF gibt es nur die 78 Farben der
Janome-Karte, andere werden durch die ähnlichste ersetzt.

**Der Stoff zieht sich zusammen oder am Rand entstehen Lücken.** Passenden Stoff einstellen, festeres Stickvlies
verwenden, Verzugsausgleich erhöhen.

**Unterfaden ist oben sichtbar.** Das liegt an der Fadenspannung der Maschine, nicht an der Datei.

**Etwas funktioniert nicht, wie finde ich die Ursache?** **Hilfe > Protokoll anzeigen** zeigt, was die Anwendung
getan hat und welche Fehler aufgetreten sind. Die Anwendung bewahrt die Protokolle der letzten zehn Starts auf.
Dateisperren schützen die Protokolle geöffneter Fenster. Unterstützt das Dateisystem keine Sperren, prüft die
Anwendung stattdessen die lokale Prozessnummer. In einem gemeinsam genutzten Ordner kann sie dann laufende
Sitzungen auf anderen Rechnern nicht zuverlässig erkennen. Pro Start bleiben bis zu zwei Dateien
mit je 2 MB erhalten. Bei langen Protokollen zeigt das Fenster zuerst die neuesten Einträge.
Mit **Ganzes Protokoll anzeigen** kannst du beide gespeicherten Teile prüfen. **Alles kopieren** kopiert
alle gespeicherten Einträge des gewählten Starts, auch wenn du nur die Vorschau siehst.

Das Protokoll bleibt auf deinem Computer. Die Anwendung lässt den eingegebenen Monogrammtext und den im
Stickmuster gespeicherten Namen weg. Prüfe vor dem Weitergeben die Datei- und Ordnernamen, die solche
Angaben enthalten können. Die Befehlszeile schreibt ihre Meldungen direkt ins Terminal.

**Wo liegen Einstellungen und Protokolle?** Unter Linux in `~/.config/vibe-embroidery`, unter Windows in
`%APPDATA%\vibe-embroidery`. Die Protokolle stehen dort im Unterordner `logs`.
