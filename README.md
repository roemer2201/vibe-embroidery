# Vibe Embroidery

Stickdateien ansehen, prüfen und selbst erstellen, unter Windows und Linux.

![Hauptfenster mit einer Applikation aus vier Stoffen](docs/images/hauptfenster.png)

## Was die Anwendung kann

- **Stickdateien anzeigen** (JEF, JEF+ und DST): mit Rahmen, Raster und realistischen Fäden. Eine Simulation
  zeigt Stich für Stich, wie das Motiv entsteht. Die Ordnerübersicht zeigt alle Stickdateien als Vorschau.
- **Bilder umwandeln**: Logos, Cliparts und Grafiken werden zu Füllstich und Satin, Strichzeichnungen zu
  sauberen Linien. Lesbar sind PNG, JPG, SVG, BMP, GIF, WebP und TIFF.
- **Applikationen** aus mehreren Stofflagen: je Farbe wählbar, mit Platzierungslinie, Heftlinie,
  Abdecknaht, Schnittvorlage in Originalgröße und druckbarem Ablaufplan.
- **Monogramme und Schriftzüge**: elf mitgelieferte Schriften und die Schriften des Computers, sechs
  Anordnungen, zehn Zierrahmen. Text und Schrift bleiben später änderbar.
- **Bearbeiten**: verschieben, drehen, Größe ändern, Garn, Stichart, Dichte und Reihenfolge anpassen, mit
  Rückgängig-Funktion.
- **Prüfen vor dem Sticken**: Rahmengröße, Stichlängen, zu dichte Stellen, höchste Stichzahl.
- **Speichern für die Maschine**: als JEF oder DST, auf Wunsch direkt in den richtigen Ordner auf dem
  USB-Stick. Jede Datei wird danach zurückgelesen und mit dem Entwurf verglichen.

Entwickelt wurde die Anwendung für die Janome Memory Craft 550E, die gängigen Rahmen sind hinterlegt.

> **Stand: erste Version.** Die Dateien sind automatisch geprüft, aber noch nicht auf einer echten Maschine
> gestickt worden. Bitte neue Motive zuerst auf einem Reststück ausprobieren.

## Installation

Fertige Pakete entstehen bei jeder Änderung automatisch. Sie liegen auf GitHub unter **Actions**, beim
neuesten erfolgreichen Lauf, im Abschnitt **Artifacts** (14 Tage lang, Anmeldung bei GitHub nötig).
Veröffentlichte Versionen stehen unter **Releases**.

### Ubuntu 24.04 oder neuer

```bash
sudo apt install ./vibe-embroidery_0.1.0_amd64.deb
```

Danach steht "Vibe Embroidery" im Anwendungsmenü. Entfernen: `sudo apt purge vibe-embroidery`

### Windows

1. `vibe-embroidery-0.1.0-windows-x86_64.zip` in einen beliebigen Ordner entpacken.
2. `vibe-embroidery.exe` starten.

Die Programme sind nicht digital signiert. Windows warnt deshalb beim ersten Start; über
**Weitere Informationen** und **Trotzdem ausführen** geht es weiter.

### Andere Linux-Systeme

`vibe-embroidery-0.1.0-linux-x86_64.tar.gz` entpacken und `vibe-embroidery` darin starten. Nötig sind
eine grafische Oberfläche und mindestens die glibc 2.38, also zum Beispiel nicht Rocky Linux 9.

### Aus dem Quellcode

Mit [uv](https://docs.astral.sh/uv/), das alles Nötige selbst einrichtet:

```bash
git clone https://github.com/roemer2201/vibe-embroidery.git
cd vibe-embroidery
uv run vibe-embroidery
```

Oder mit Python 3.12 oder neuer:

```bash
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/vibe-embroidery
```

Unter Ubuntu braucht die Oberfläche dafür außerdem `sudo apt install libxcb-cursor0 libegl1`.

## Erste Schritte

1. **Bild umwandeln** anklicken und zum Beispiel [`examples/segelboot.svg`](examples/segelboot.svg) öffnen.
2. Oben rechts zwischen "Alles sticken" und "Applikation" wählen, Größe und Garnfarben anpassen, einfügen.
3. Unten auf **Abspielen** drücken und zusehen, wie das Motiv entsteht.
4. **Für die Maschine speichern** wählen.

Alles Weitere steht im [Handbuch](docs/HANDBUCH.md), unter anderem, was beim Speichern für die großen
Rahmen RE28b und RE36b zu beachten ist.

## Befehlszeile

`vibe-embroidery-cli` bietet dieselben Funktionen ohne Fenster:

```bash
vibe-embroidery-cli info blume.dst
vibe-embroidery-cli convert blume.dst blume.jef blume.png
vibe-embroidery-cli picture logo.png logo.jef logo.pdf --width 80 --applique
vibe-embroidery-cli monogram ABC abc.jef --layout round --frame circle
```

Mehr dazu zeigt `--help`, auch hinter jedem einzelnen Befehl.

## Entwicklung

| Aufgabe | Befehl |
| --- | --- |
| Umgebung einrichten | `uv sync` |
| Tests | `uv run pytest -n auto` |
| Stil und Typen | `uv run ruff check . && uv run mypy` |
| Pakete für Linux | `packaging/build-package.sh` |
| Paket für Windows | `packaging/build-windows.ps1` |

Aufbau, Verfahren, Quellen und offene Punkte beschreibt die [Planung](docs/PLANUNG.md). Programmcode
enthält nur ASCII-Zeichen, die deutschen Texte der Oberfläche liegen in
`src/vibe_embroidery/ui/translations/de.json`.

Eine neue Version veröffentlichen: Versionsnummer in `src/vibe_embroidery/__init__.py` und
`debian/changelog` erhöhen, dann einen passenden Tag wie `v0.2.0` hochladen. GitHub baut die Pakete und
legt die Veröffentlichung an.

## Lizenz

Für den eigenen Programmcode ist noch keine Lizenz festgelegt. Die mitgelieferten Schriften stehen unter
der SIL Open Font License, ihre Texte liegen neben den Schriftdateien. Die Pakete enthalten außerdem
Python, Qt (LGPL) und weitere freie Bibliotheken; deren Lizenztexte liegen im Paket unter `_internal/licenses`.
