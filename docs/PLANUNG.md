# Planung: Vibe Embroidery

Anwendung zum Anzeigen, Erstellen und Umwandeln von Stickdateien unter Windows und Linux,
abgestimmt auf eine Janome Memory Craft 550E.

Stand der Planung und der Umsetzung: 24.12.2026. Alle sechs Phasen sind umgesetzt, der Test auf der echten
Maschine steht noch aus (siehe [Offene Punkte](#9-offene-punkte)).

---

## 1. Ziele

### Anforderungen aus dem Auftrag

| Nr. | Anforderung | Umsetzung |
| --- | --- | --- |
| A1 | Windows und Linux | Eine Codebasis in Python mit Qt-Oberfläche |
| A2 | Stickdateien anzeigen | Realistische Fadenansicht, Stichansicht, Simulation Stich für Stich |
| A3 | Bilder in Stickdateien umwandeln | Zwei Verfahren: Grafiken (Flächen) und Strichzeichnungen (Linien) |
| A4 | Monogramme | Schriften, Layouts mit 1 bis 3 Buchstaben, Rahmenformen, dazu freie Schriftzüge |
| A5 | Formate DST und JEF | Lesen und Schreiben, mit automatischer Prüfung jeder geschriebenen Datei |
| A6 | Bilder als Applikation (mehrlagig), nachträglich ergänzt | Eigene Stichart mit Platzierungslinie, Heftlinie und Abdecknaht je Stofflage, dazu Ablaufplan und Schnittvorlage |

### Festlegungen aus der Rückfrage

- Maschine: **Memory Craft 550E**. Alle gängigen Rahmen werden hinterlegt.
- Bildarten: **Logos, Cliparts, Grafiken** und **Strichzeichnungen**. Fotos sind vorerst kein Ziel.
- Technik: **Python + Qt**.
- Installation: **fertige Pakete** für Windows und Linux, **.deb für Ubuntu** und Start **aus dem Quellcode**.

### Daraus abgeleitete Anforderungen

- **Eigenes Projektformat.** DST und JEF enthalten nur Stiche, keine Formen. Ohne Projektdatei
  könnte man eine umgewandelte Grafik später nicht mehr sauber skalieren oder in der Dichte ändern.
- **Nachbearbeitung.** Keine Automatik trifft immer die richtige Stichart. Jede Fläche muss
  danach einzeln änderbar sein (Stichart, Farbe, Winkel, Dichte, Reihenfolge).
- **Prüfung vor dem Sticken.** Zu große Motive, zu lange oder zu kurze Stiche und zu hohe Dichte
  sollen auffallen, bevor Stoff oder Nadel darunter leiden.
- **Oberfläche auf Deutsch**, umschaltbar auf Englisch.

### Vorerst keine Ziele

Fotostickerei, freies Bearbeiten einzelner Knotenpunkte, weitere Dateiformate (PES, VP3 usw.)
und das Schreiben des editierbaren Janome-Formats JEF+. Lesen lässt es sich, weil die Stiche darin genauso
abgelegt sind wie in JEF. Die Architektur soll das Übrige nicht verbauen.

---

## 2. Rahmenbedingungen der Maschine

| Eigenschaft | Wert | Quelle |
| --- | --- | --- |
| Größtes Stickfeld | 200 x 360 mm (Rahmen RE36b) | [J1] |
| Lesbare Formate | JEF, JEF+, JPX, **DST** | [J2], [J3] |
| Farben bei DST | Maschine vergibt sie selbst, weil DST keine Farben kennt | [J3] |
| Stiche je Motiv | höchstens 200.000 | [J4] |
| Geschwindigkeit | 400 bis 860 Stiche pro Minute | [J1] |
| USB-Stick | FAT16 oder FAT32, Ordner `EMB/Embf` | [J3], [J5] |
| Fadenschnitt | Sprungfäden ab einstellbarer Länge (Standard 3 mm), zusätzlich über Schnittbefehle in der Datei | [J6] |

Die Produktseiten von Janome nennen DST nicht, Bedienungsanleitung und Datenblatt dagegen schon.
Für den Alltag ist **JEF die erste Wahl**, weil dort die Farben enthalten sind.

### Rahmen und JEF-Rahmencodes

Eine JEF-Datei enthält einen Code für den vorgesehenen Rahmen. Eine offizielle Beschreibung gibt es
nicht, nur Ergebnisse aus Reverse Engineering, die sich teilweise widersprechen, und Rückschlüsse aus echten Dateien:

| Rahmen | Stickfeld | Code | Bewertung |
| --- | --- | --- | --- |
| C | 50 x 50 mm | 1 | beide Quellen gleich [F1], [F2] |
| A | 126 x 110 mm | 3 | beide Quellen gleich (Code 0 ist strittig) |
| B, RE20b | 140 x 200 mm | 2 | beide Quellen gleich |
| SQ20b | 200 x 200 mm | 4 | laut [F2], laut [F1] dagegen 230 x 200 mm; in der Praxis bewährt [F5] |
| SQ14b | 140 x 140 mm | 15 | aus der Datei zu einer Anleitung, die den SQ14b nennt [F11] |
| RE10b | 100 x 40 mm | - | nicht dokumentiert, der nächstgrößere bekannte Code passt |
| RE28b | 200 x 280 mm | 41 | aus einem Paket von Janome Australien: Das Infoblatt nennt den RE28b, die JEF-Datei dazu enthält 41 [F12] |
| RE36b | 200 x 360 mm | **?** | **nicht bekannt**. JPX-Dateien für diesen Rahmen enthalten nur den Platzhalter 65535 [F13] |

Die Codes 15 und 41 sind an einer Maschine noch nicht geprüft. Weitere Codes kommen in echten Dateien von Janome
vor [F8], [F10]. Ihre Rahmen sind nur aus Motivgröße oder Begleittext erschlossen, die Anwendung benutzt sie nicht:
28 (230 x 230 mm), 29 (230 x 300 mm, auch in [F6] beobachtet), 37 (140 x 180 mm), 39 (200 x 200 mm), 46 (280 x 460 mm) und 47 (280 x 280 mm).

**Der fehlende Code für den RE36b ist das größte bekannte Risiko.** Ein Nutzer berichtet, dass eine Elna-Maschine
JEF-Dateien für 200 x 280 mm nicht in der Liste anzeigt, wenn sie mit der verbreiteten freien Bibliothek geschrieben
wurden. Dieselben Motive in 200 x 200 mm funktionieren [F4], [F5].

Für den RE36b bietet die Anwendung deshalb drei Wege:

1. **Code lernen:** Eine vorhandene JEF- oder JEF+-Datei für diesen Rahmen öffnen, die Anwendung liest den Code
   aus und merkt ihn sich für den Rahmen. Motive, die eine Maschine wie die 500E auf den Stick speichert, sind JEF+ [F14].
2. **DST verwenden:** Dieses Format kennt keinen Rahmencode, und die Maschine kann es laut Anleitung lesen.
3. **Trotzdem als JEF speichern**, mit dem Platzhalter 65535 und deutlichem Hinweis.

---

## 3. Technik

| Baustein | Wahl | Begründung |
| --- | --- | --- |
| Sprache | Python ab 3.12 | Standard unter Ubuntu 24.04, gute Bibliotheken für Bild und Geometrie |
| Oberfläche | PySide6 (Qt 6, LGPL) | Läuft nativ auf Windows und Linux |
| DST/JEF | pystitch (MIT) | Gepflegter Fork von pyembroidery, wird von Ink/Stitch verwendet |
| Geometrie | shapely (BSD) | Robuste Flächenoperationen |
| Numerik | numpy, scipy (BSD) | Schnelle Bildverarbeitung, Voronoi-Diagramm für Mittelachsen |
| Bilder | Pillow (MIT-CMU), QtSvg | PNG, JPG, BMP, GIF, WebP, TIFF und SVG |
| Schriften | uharfbuzz (Apache 2.0) | Umrisse und korrekte Buchstabenabstände. Das zuerst geplante fontTools war dadurch überflüssig |
| Pakete | PyInstaller, debhelper | Bündelt Python und Bibliotheken, kein installiertes Python nötig. Das `.deb` überlässt Systembibliotheken Ubuntu |
| Versionen | uv mit `uv.lock` | Jeder Bau verwendet genau dieselben Bibliotheken |

Bewusst nicht dabei ist OpenCV: Alles Nötige deckt scipy ab, das ohnehin gebraucht wird.
Ink/Stitch steht unter der GPL. Dessen Code wird nicht übernommen, nur die öffentliche Dokumentation
dient als Orientierung.

### Schichten

```
ui/          Oberfläche (Qt)           cli.py   Kommandozeile
   \                                   /
    core/      Dokument, Elemente, Garne, Rahmen, Prüfungen, Projektdatei
    digitize/  Stichgeneratoren: Laufstich, Satin, Füllstich, Unterlage, Reihenfolge
    imaging/   Bild laden, Farben trennen, Umrisse und Mittellinien
    lettering/ Schriften, Layouts, Rahmenformen, Monogramme
    formats/   DST und JEF
```

Alles unterhalb der Oberfläche kommt ohne Qt aus (einzige Ausnahme: das Einlesen von SVG).
Dadurch ist es ohne Bildschirm testbar und per Kommandozeile nutzbar.

### Datenmodell

- **Dokument:** Name, Rahmen, Stoff, Liste von Elementen in Stickreihenfolge.
- **Element:** entweder eine **Form** (Fläche oder Linien mit Stichart und Einstellungen) oder
  **fertige Stiche** aus einer geöffneten Stickdatei.
- **Gruppe:** fasst Elemente zusammen, zum Beispiel ein Monogramm. Merkt sich das "Rezept",
  damit Text und Schrift später änderbar bleiben.
- **Stichplan:** Ergebnis der Berechnung. Folge von Fadenläufen mit Farbe und Übergang
  (weiternähen, Sprung, Fadenschnitt, Farbwechsel).

Dokumente sind unveränderlich. Jede Änderung erzeugt eine neue Fassung, die unveränderte Teile
mitbenutzt. Rückgängig und Wiederholen sind damit einfach und zuverlässig. Stiche werden je Element
zwischengespeichert und nur bei Änderungen neu berechnet.

Koordinaten: Millimeter, Ursprung in der Rahmenmitte, x nach rechts, y nach unten.

---

## 4. Verfahren

### 4.1 Füllstich (Tatami) für Flächen

1. Fläche in parallele Reihen im gewählten Winkel zerlegen.
2. Zusammenhängende Reihen zu Abschnitten bündeln. An Löchern und Verzweigungen beginnt ein neuer Abschnitt.
3. Abschnitte so besuchen, dass alle Wege zwischen ihnen **unter noch nicht gestickten Bereichen**
   verlaufen. Eine zusammenhängende Fläche braucht so keinen Sprung und zeigt keine Querfäden.
4. Einstiche von Reihe zu Reihe versetzen, damit keine Rillen entstehen.
5. Darunter eine Unterlage: Randlauf und weite Reihen quer zur Deckschicht.

### 4.2 Satinstich für schmale Formen und Buchstaben

Entscheidend für Monogramme und Logos. Der Umriss wird automatisch in Säulen zerlegt:

1. Mittelachse der Form über ein Voronoi-Diagramm bestimmen, Nebenäste entfernen.
2. An Verzweigungen die geradeste Fortsetzung als durchgehenden Strich behandeln. Der andere Strich
   endet mit etwas Überlappung darunter, so wie es auch von Hand digitalisiert wird (T, H, K).
3. Aus der Mittelachse ergeben sich linke und rechte Kante der Säule samt Stichrichtung.
4. An Innenkurven werden Stiche abwechselnd gekürzt, damit sich dort nicht zu viele Einstiche häufen.
5. Zu breite Säulen erhalten Zwischeneinstiche oder werden als Füllstich ausgeführt.
6. Reihenfolge: auf dem Hinweg mittiger Laufstich als Unterlage, auf dem Rückweg Satin. So entsteht
   ein Buchstabe ohne Sprung.

### 4.3 Grafiken umwandeln

1. Bild laden, Rauschen und JPG-Artefakte glätten.
2. Farben zusammenfassen (automatisch oder feste Anzahl). Mischfarben an Kanten werden der richtigen
   Seite zugeschlagen, sonst entstünden schmale Streifen in Zwischenfarben.
3. Hintergrund erkennen und zum Weglassen vorschlagen.
4. Umrisse erzeugen. **Benachbarte Flächen teilen sich dabei dieselbe Kante**, es gibt keine Spalten.
5. Stichart je Fläche vorschlagen: schmal als Satin, breit als Füllstich, sehr dünn als Laufstich.
6. Untere Flächen etwas unter die oberen ziehen, weil Garn den Stoff beim Sticken zusammenzieht.
7. Reihenfolge so wählen, dass jede Farbe nur einmal vorkommt und Wege kurz bleiben.

### 4.4 Strichzeichnungen umwandeln

1. Linien vom Hintergrund trennen (Schwellwert automatisch oder per Regler).
2. Mittellinien bestimmen, kurze Ausfransungen entfernen, an Kreuzungen glatt durchziehen.
3. Linien zu möglichst langen Fadenläufen verbinden.
4. Ausführung wählbar: Laufstich einfach, doppelt oder dreifach, oder Satin in fester oder
   gemessener Breite. Dicke Bereiche werden als Fläche gestickt.

### 4.5 Applikationen (mehrlagige Stickdateien)

Statt eine Fläche auszusticken, wird ein Stück Stoff aufgenäht. Je Stofflage entstehen drei Schritte:

| Schritt | Was die Maschine stickt | Was danach zu tun ist |
| --- | --- | --- |
| 1 Platzierungslinie | Umriss als Laufstich | Stoff auflegen, sodass die Linie ganz bedeckt ist |
| 2 Heftlinie | Umriss knapp innerhalb, hält den Stoff fest | Überstehenden Stoff knapp neben der Naht abschneiden |
| 3 Abdecknaht | Satin, Zickzack oder Langettenstich über die Stoffkante | - |

- **Stopps:** Jeder Schritt bekommt eine eigene Farbe, weil die Maschine bei jedem Farbwechsel anhält [A1], [A2].
  Der Einfarbmodus der MC550E stickt dagegen ohne Halt durch und muss ausgeschaltet sein [A2].
  Der Ablaufplan weist darauf hin.
- **Mehrere Lagen:** Gestickt wird von hinten nach vorn. Eine untere Lage reicht ein Stück unter die obere.
  Wo eine obere Lage die Kante verdeckt, entfällt nur die Abdecknaht der unteren. Platzierungs- und Heftlinie
  bleiben vollständig. So arbeiten auch kommerzielle Programme [A3]. Das wird bei jeder Änderung neu
  berechnet, Lagen lassen sich also frei verschieben und umsortieren. Liegen zwei Kanten so dicht beieinander,
  dass die obere Abdecknaht beide verdeckt, entfällt die untere ebenfalls. Sonst würden sich die Säume stapeln.
- **Aus Bildern:** Je Farbe wählbar, ob sie als Applikation, als Stickerei oder gar nicht umgesetzt wird.
  Große Flächen werden als Applikation vorgeschlagen, kleine Details als Stickerei darauf.
  Löcher, in denen eine obere Lage sitzt, bleiben im unteren Stoffstück geschlossen.
- **Vorgeschnittener Stoff:** Wahlweise entfällt der Halt zum Abschneiden. Dafür gibt es eine
  **Schnittvorlage im Maßstab 1:1** als SVG, zum Ausdrucken oder für einen Schneideplotter.
- **Ablaufplan:** Liste aller Farbwechsel mit der jeweiligen Handlung, zum Ausdrucken.
- Nebeneffekt: Auch Monogramm-Buchstaben lassen sich so als Stoffapplikation ausführen.

### 4.6 Monogramme

- Anordnungen: Text in einer Zeile oder im Bogen, drei Buchstaben klassisch (Mitte größer), als Kreis oder
  als Raute, zwei oder drei Buchstaben überlappend.
- Zierrahmen: Kreis, Doppelkreis, Oval, Quadrat, Rechteck, abgerundetes Rechteck, Raute, Bogenkreis, Herz,
  Lorbeerkranz.
- Schriften: mitgelieferte freie Schriften (Open Font License) und alle auf dem Rechner installierten.
- Mindeststrichbreite, damit feine Haarlinien von Schreibschriften stickbar bleiben.

### 4.7 Standardwerte

| Parameter | Standard | Herkunft |
| --- | --- | --- |
| Reihenabstand Füllstich | 0,25 mm (benachbarte Reihen) | Vorgabe von Ink/Stitch laut [P5] |
| Stichlänge Füllstich | 4,0 mm | [P1], [P4] |
| Versatz | ein Viertel der Stichlänge | [P1] |
| Satinabstand | 0,40 mm (Spitze zu Spitze) | Vorgabe von Ink/Stitch laut [P5] |
| Satin teilen ab | 7,0 mm Breite | [P1] |
| Zugausgleich | Baumwolle 0,20 mm, T-Shirt 0,35 mm, Fleece 0,40 mm | [P2] |
| Unterlage Füllstich | quer, dreifacher Reihenabstand | [P3] |
| Unterlage Schrift | unter 5 mm Höhe keine, bis 10 mm Mittellauf, darüber Randlauf | [P6] |
| Unterlage Säulen | Mittellauf bei 2 bis 3 mm Breite, Zickzack bei breiten Säulen | [P7] |
| Applikation: Lage der Abdecknaht | mittig auf der Kante, Langettenstich 1,5 mm nach innen versetzt | [A4] |
| Applikation: Überdeckung an Lagen | halbe Breite der Abdecknaht | [A5] |

**Vorsicht bei Dichteangaben:** Manche Programme messen den Abstand jeder Reihe, andere nur jeder
zweiten. Ein Wert von 0,4 mm kann deshalb zwei verschiedene Dichten bedeuten. In der Anwendung ist
immer der Abstand **benachbarter** Reihen gemeint, und das steht auch so an der Einstellung.

Alle übrigen Werte (zum Beispiel für Jeans, Filz oder dünne Stoffe) sind eigene Startwerte.
Sie ersetzen keinen Probestick auf dem echten Stoff.

---

## 5. Oberfläche

```
+--------------------------------------------------------------------------+
| Menü und Werkzeugleiste: Neu, Öffnen, Speichern, Exportieren,            |
|                          Bild umwandeln, Monogramm, Rückgängig, Ansicht  |
+----------------+----------------------------------------+----------------+
| Objekte        |                                        | Eigenschaften  |
| (Reihenfolge,  |        Stickansicht mit Rahmen,        | (Stichart,     |
|  Farbe,        |        Raster und Stoffhintergrund     |  Farbe, Dichte)|
|  sichtbar)     |                                        +----------------+
|                |                                        | Infos, Prüfung |
+----------------+----------------------------------------+----------------+
| Simulation: Abspielen, Tempo, Schieberegler, Stich x von y               |
+--------------------------------------------------------------------------+
```

- **Bild umwandeln:** Dialog mit Vorschau, Farbliste (anhaken, Garnfarbe wählen) und wenigen Reglern.
- **Monogramm:** Dialog mit Live-Vorschau.
- **Export:** Format, Fadenschnitt, Rahmencode, optional direkt in den richtigen Ordner auf dem USB-Stick.
- Aufwendige Berechnungen laufen im Hintergrund, die Oberfläche bleibt bedienbar.
- **Protokoll:** Je Programmstart eine Datei neben den Einstellungen, damit sich zwei offene Fenster nicht stören
  und nach einem Absturz noch etwas da ist. Aufgezeichnet werden Versionen, Befehle, Dateien, Meldungen und alle
  unerwarteten Fehler, auch die von Qt. Anzeige über das Menü **Hilfe**.

---

## 6. Qualitätssicherung

| Bereich | Prüfung |
| --- | --- |
| Formate | Schreiben, Zurücklesen, Vergleich. Zusätzlich Prüfung der Header-Felder Byte für Byte |
| Export im Betrieb | Jede exportierte Datei wird sofort zurückgelesen und mit dem Stichplan verglichen |
| Echte Dateien | Einmalig mit 112 DST-, 273 JEF- und 99 JEF+-Dateien [F8], [F9], [F10]: Jeder Stich stimmt mit einem zweiten, unabhängig geschriebenen Leser überein. Die Dateien sind urheberrechtlich geschützt und liegen deshalb nicht im Repository |
| Stichgeneratoren | Messung: Deckung der Fläche, Stiche außerhalb der Form, kürzester und längster Stich |
| Monogramme | Alle mitgelieferten Schriften mit allen Buchstaben, inklusive Umlauten |
| Bildumwandlung | Synthetische Testbilder mit bekannter Lösung |
| Applikationen | Reihenfolge der Schritte, Halt zwischen allen Schritten, keine Abdecknaht unter einer oberen Lage |
| Oberfläche | Automatisierte Bedienung ohne Bildschirm, dazu Sichtprüfung von Bildschirmfotos |
| Plattformen | GitHub Actions unter Ubuntu und Windows, Start der fertigen Pakete als Test |

Programmcode und Skripte enthalten nur ASCII-Zeichen, ein Test stellt das sicher. Deutsche Texte der
Oberfläche liegen in einer getrennten Übersetzungsdatei.

---

## 7. Phasen

| Phase | Inhalt | Fertig, wenn | Stand |
| --- | --- | --- | --- |
| 1 Grundlage | Projektgerüst, Garne, Rahmen, Datenmodell, DST/JEF | Dateien überstehen Lesen und Schreiben unverändert | erledigt |
| 2 Stichgeneratoren | Laufstich, Füllstich, Satin, Unterlage, Reihenfolge | Messwerte für Deckung und Stichlängen stimmen | erledigt |
| 3 Bilder | Grafiken, Strichzeichnungen und Applikationen | Testbilder ergeben stickbare Motive ohne Nacharbeit | erledigt |
| 4 Monogramme | Schriften, Layouts, Rahmenformen | Alle Schriften und Buchstaben bestehen die Messung | erledigt |
| 5 Oberfläche | Anzeige, Simulation, Bearbeitung, Dialoge, Export | Alle Anforderungen A1 bis A6 sind bedienbar | erledigt |
| 6 Auslieferung | Kommandozeile, Pakete, .deb, CI, Handbuch | Pakete starten auf frischen Systemen | erledigt, siehe unten |

Geprüft ist die Auslieferung so: Das `.deb` wird in frischen Systemen mit Ubuntu 24.04 und 26.04 installiert,
benutzt und wieder entfernt. Unter Windows Server 2025 laufen alle Tests, und das fertige Paket öffnet dort sein
Fenster und erstellt Dateien. Ein Test unter Windows 11 mit einem Menschen davor steht noch aus.

---

## 8. Risiken

| Risiko | Auswirkung | Umgang damit |
| --- | --- | --- |
| Rahmencode RE36b unbekannt, SQ14b und RE28b ungeprüft | JEF erscheint evtl. nicht auf der Maschine | Code lernen, DST als Ausweg, Warnung (Kapitel 2) |
| Kein Test an der echten Maschine möglich | Dichte oder Zugausgleich passen nicht | Dokumentierte Standardwerte, Stoffvorgaben, Probestick nötig |
| Automatik erkennt Formen falsch | Unschöne Stichrichtung | Jede Fläche bleibt nachträglich änderbar |
| Feine Schriften | Haarlinien reißen oder verschwinden | Mindeststrichbreite, Warnung bei zu kleiner Schrift |
| Einfarbmodus an der Maschine aktiv | Applikation läuft ohne Halt durch | Hinweis im Ablaufplan und beim Export |
| Sehr viele Stiche | Träge Anzeige | Zwischengespeicherte Darstellung, vereinfachte Ansicht beim Herauszoomen |

---

## 9. Offene Punkte

1. **JEF- oder JEF+-Beispieldatei** für den RE36b, damit der Rahmencode feststeht. Für SQ14b und RE28b fehlt noch
   die Bestätigung an der Maschine.
2. **Lizenz** des Projekts. Bis zur Entscheidung enthält das Repository keine Lizenzdatei.
3. **Probestick**, um Dichte und Zugausgleich an Maschine und Garn anzupassen.
4. **Ansprechpartner im `.deb`** (`Maintainer` in `debian/control`). Dort steht ein neutraler Platzhalter.

## 10. Ideen für später

Weitere Formate (PES, VP3, EXP), Fotostickerei, Farbverläufe, eigene Garntabellen. Bei Applikationen, deren
Stoffstücke sich nicht berühren, ließen sich gleiche Schritte zusammenfassen, damit die Maschine seltener anhält.

---

## Quellen

Die Seiten wurden über eine Websuche ausgewertet. Ein direkter Abruf war während der Planung wegen der
Netzwerkfreigaben der Arbeitsumgebung nicht möglich. Quelltexte von Paketen aus PyPI und crates.io wurden gelesen.
Die Quellen [F8] bis [F14] wurden später direkt abgerufen.

**Maschine**

- [J1] Janome Kanada, Produktseite MC550E: <https://www.janome.ca/product/memory-craft-550e/>
- [J2] Janome, Embroidery Specs MC550E: <https://www.janome.com/wp-content/uploads/2024/10/mc550e-embroidery-specs.pdf>
- [J3] Janome, Bedienungsanleitung MC550E Limited Edition: <https://www.janome.com/wp-content/uploads/2019/11/inst-mc550e_le.pdf>
- [J4] Janome Australien, Produktseite MC550E: <https://janome.com.au/product/mc550e/>
- [J5] Janome, USB-Stick vorbereiten: <https://www.janome.com/wp-content/uploads/2024/10/formatting-your-usb-stick-for-first-time-use-550e.pdf>
- [J6] Bedienungsanleitungen MC500E und MC550E: <https://www.manualslib.com/manual/1054581/Janome-Memory-Craft-500e.html?page=55>, <https://www.manualslib.com/manual/2688753/Janome-Memory-Craft-550e.html>
- [J7] Janome, Motive ohne Software auf den Stick übertragen (ältere Modelle): <https://www.janome.com/wp-content/uploads/2024/09/transferring-designs-to-usb-stick-or-ata-card-no-software.pdf>

**Dateiformate**

- [F1] KDE Liberty, JEF: <https://community.kde.org/Projects/Liberty/File_Formats/Janome_Embroidery_Format>
- [F2] EduTech Wiki, JEF: <https://edutechwiki.unige.ch/en/Embroidery_format_JEF>
- [F3] KDE Liberty, DST: <https://community.kde.org/Projects/Liberty/File_Formats/Tajima_Ternary>
- [F4] Ink/Stitch, Issue 2702 "Hoop size setting": <https://github.com/inkstitch/inkstitch/issues/2702>
- [F5] Inkscape-Forum, JEF für Janome/Elna: <https://inkscape.org/forums/embroidery/converting-inkstitch-embroidery-files-for-a-janomeelna-machine/>
- [F6] oxideav-embroidery, Quelltext `jef.rs`: <https://crates.io/crates/oxideav-embroidery>
- [F7] pystitch: <https://pypi.org/project/pystitch/>
- [F8] Kostenlose Motive von Janome Australien (JEF, JEF+), Links beim Händler Everton Park: <https://www.janomesewingcentre.com.au/free-embroidery-designs/>
- [F9] Gunold, kostenlose Motive (DST mit Farbplan): <https://www.gunold.com/faqs/free-embroidery-designs/all-embroidery-designs/>
- [F10] Sew4Home, kostenlose Motive (JEF, JEF+, JPX): <https://sew4home.com/category/decor/embroidery-designs/>
- [F11] Sew4Home, Untersetzer im SQ14b mit JEF-Datei: <https://sew4home.com/in-the-hoop-embroidered-coasters/>
- [F12] Janome Australien, Paket mit Infoblatt "DRAGON TEMPLATE" und JEF-Datei: <https://janome.com.au/wp-content/uploads/2019/04/Janome-Dragon-Embroidery-Designs.zip>
- [F13] Sew4Home, Motive für den RE36b (JPX): <https://sew4home.com/embroidered-peace-pillow-set-floral-word-floral-symbol/>
- [F14] Janome Australien, Dateiformate: <https://www.janome.com.au/saving-files-for-janome-embroidery-machines/>

**Stickparameter**

- [P1] Wilcom, Satin und Tatami: <https://wilcom.com/resources/blog/mastering-basic-stitch-types-satin-stitch-and-tatami-stitch>
- [P2] Wilcom, Pull Compensation: <https://docs.wilcom.com/embroiderystudio/26/en/OnlineHelp/Quality/underlays/Apply_automatic_pull_compensation.htm>
- [P3] Ink/Stitch, Einführung Sticharten: <https://inkstitch.org/tutorials/resources/beginner-video-tutorials/04-stitch-types-transcript>
- [P4] Ink/Stitch 3.3.0: <https://inkstitch.org/en/2026-07-31-v3.3.0>
- [P5] Zweitquelle zu den Ink/Stitch-Vorgaben: <https://github.com/bobbymarko/cli-anything-inkstitch/blob/main/skills/embroidery-digitization/SKILL.md>
- [P6] Wilcom, Unterlage für Schrift: <https://docs.wilcom.com/embroiderystudio/26/en/OnlineHelp/Lettering/lettering_advanced/Setting_lettering_underlay.htm>
- [P7] Wilcom, Laufstich-Unterlage: <https://docs.wilcom.com/embroiderystudio/26/en/OnlineHelp/Quality/underlays/Run_stitch_underlay_settings.htm>

**Applikationen**

- [A1] Ink/Stitch, Applikationen: <https://inkstitch.org/tutorials/applique/>
- [A2] Bedienungsanleitung MC550E, Farbwechsel und "Single color sewing": wie [J3], [J6]
- [A3] Hatch, Partial Appliqué: <https://hatchembroidery.com/resources/blog/introducing-the-applique-tool-in-hatch-embroidery-digitizer>
- [A4] Bernina, Einstellungen für Applikationen: <https://softwarehelp.bernina.com/en/MainHelp/PART_Special/applique/applique-8.htm>
- [A5] Hatch, Überlappungen bei Applikationen: <https://embroideryhoopstore.com/blogs/articles/hatch-applique-tool-workflow-digitize-de-bulk-overlaps-and-sequence-for-faster-stitching>

**Paketbau**

- PyInstaller: <https://pyinstaller.org/en/stable/usage.html>
- Qt, Voraussetzungen unter Linux: <https://doc.qt.io/qt-6/linux-requirements.html>
