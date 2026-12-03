# Officina Plugin (Druckteile messen)

> **English version:** [part_check.md](../../../en/guides/plugins/part_check.md)

**Datei:** `aifred/plugins/tools/part_check/`

Misst fertige 3D-Druckteile aus dem Dokumentenordner (STEP und STL). Der Zweck: Ein Teil, das ein Agent
konstruiert hat, ist erst fertig, wenn es gemessen ist, und der Benutzer bekommt die gemessenen Werte genannt,
nicht nur „fertig“. Die Anleitung des Werkzeugs (`prompts/<de|en>/measure_part.txt`) sagt dem Modell das und
enthält die Konstruktionsregeln für den FDM-Druck, mit den Werten aus den Einstellungen.

## Tool

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `measure_part` | Ein bis acht Dateien (`.step`, `.stp`, `.stl`) messen; bei mehreren STEP-Teilen auch die Durchdringung jedes Paares | READONLY |

`checks_work`: Der Prüfer der Rezension (Censor) behält das Werkzeug. Es gehört dem Eigentümer: Wer nicht im
Kontext des Eigentümers spricht (fremder Absender, Peer, Webhook), bekommt es nicht, wie alle Werkzeuge, die den
Dokumentenordner lesen.

### Parameter

| Parameter | Typ | Pflicht | Beschreibung |
|-----------|-----|---------|--------------|
| `paths` | Liste von Strings | ja | Dateien im Dokumentenordner, wie `list_files` sie zeigt; höchstens `MAX_PARTS_PER_CALL` (8), weil jedes STEP-Paar einen eigenen Lauf braucht (28 Paare bei 8 Teilen) |

Ein Pfad außerhalb des Dokumentenordners (`..`, absolut, Symlink hinaus) wird von `file_manager.safe_resolve` abgelehnt,
wie bei `read_file`. Eine Datei, die fehlt, von anderer Art ist oder sich nicht lesen lässt, steht im Ergebnis mit dem
Grund; die anderen Dateien werden trotzdem gemessen.

## Was gemessen wird

Je Teil, alles in mm, mm² und mm³ (Punkt als Dezimaltrennzeichen, ohne Tausendertrennung, Nachkommastellen in
`config.py`; Text für das Modell, deshalb kein `format_number`):

- **Format, gültig, Körper, geschlossen.** STEP: OpenCascades Gültigkeitsprüfung, Zahl der Volumenkörper, jede Schale
  geschlossen. STL: keine Gültigkeitsprüfung („nicht geprüft“); Körper = zusammenhängende Teile des Netzes;
  geschlossen = jede Kante in genau zwei Dreiecken (eigene numpy-Prüfung, binär und ASCII). Bei einem offenen Netz
  stehen die Zahl der offenen und der mehrfach belegten Kanten dabei, und Volumen und Überhang gelten als unzuverlässig.
  Winden die Dreiecke eines geschlossenen Netzes nach innen, rechnet die Messung das Volumen positiv und dreht für den
  Überhang die Normalen; uneinheitliche Windung wird gemeldet.
- **Volumen und Oberfläche.** STEP exakt aus der Geometrie, STL aus den Dreiecken.
- **Umschließender Quader** (min, max, Größe je Achse).
- **Bauraum.** Wie das Teil gespeichert ist (Z oben), und ob es nach einer 90°-Drehung um Z passt. Passt es nicht,
  steht je Achse, um wie viel es zu groß ist. Spielraum beim Vergleich: `FIT_TOLERANCE_MM`.
- **Überhang.** Fläche (mm² und Anteil der Oberfläche) der nach unten zeigenden Dreiecke, deren Fläche mehr als der
  Überhangwinkel von der Senkrechten abweicht (senkrechte Wand 0°, waagerechte Decke 90°; die 45°-Fase, die die
  Anleitung empfiehlt, zählt nicht, `OVERHANG_SINE_EPSILON` fängt Rundungsrauschen), ohne die Dreiecke auf dem
  Druckbett (alle Ecken bei z = kleinstes z, `BED_CONTACT_TOLERANCE_MM`). Die Fläche, die flach auf dem Bett liegt, steht
  daneben. Ein STEP-Teil wird dafür feiner vernetzt (`TESSELLATION_*`).
- **Zylindrische Flächen (nur STEP).** Gruppiert nach Durchmesser und Achsenlage (senkrecht, waagerecht, schräg). Eine
  **Bohrung** oder ein **Zapfen** ist es nur, wo die Flächen einer Achse zusammen den Kreis schließen (mindestens
  `FULL_CIRCLE_MIN_DEGREES`; Material außen = Bohrung, innen = Zapfen). Alles andere heißt „partial cylindrical
  surface“ (eine Verrundung, ein Langlochende, eine angeschnittene Bohrung): geraten wird nicht.

Bei mehreren Dateien, wenn mindestens zwei STEP-Teile gemessen wurden: das **Durchdringungsvolumen** jedes Paares
(Schnittmenge der Körper, in der Lage der Dateien) mit Anteil am kleineren Teil. Für STL gibt es keine Durchdringung,
Boolesche Operationen auf Netzen sind nicht verlässlich; das Ergebnis nennt die übergangenen STL-Dateien ausdrücklich.

## Absturzsicherheit: ein Kindprozess je Messung

Das Lesen fremder Dateien mit OpenCascade kann den Prozess abstürzen lassen (am 02.12.2026 gesehen: Exit 139). Deshalb
läuft keine Messung im Serverprozess. `worker_process.py` startet je Datei (und je STEP-Paar) einen Kindprozess:
`python -I measure_worker.py`, die Anfrage als JSON auf stdin, das Ergebnis als JSON auf stdout.

- `-I`: kein Benutzerpaketordner, keine Umgebungsvariablen, nichts aus dem Arbeitsordner im Pfad. Deshalb steht
  `measure_worker.py` für sich: Es importiert kein Modul des Plugins oder von aifred. Der Server importiert es nur für
  seine Datenklassen (`Parameters`, `PartMeasurement`), damit das JSON zwischen beiden eine Definition hat; `build123d`
  und `OCP` importiert nur der Kindprozess.
- Der Kindprozess setzt zuerst `RLIMIT_AS` (`CHILD_MEMORY_LIMIT_MB`, 4096) und `RLIMIT_CORE` 0, bevor er etwas Großes
  importiert (kein `preexec_fn` im Server mit seinen vielen Threads).
- Umgebung nur `MALLOC_ARENA_MAX=2` (`CHILD_MALLOC_ARENAS`): OpenCascade startet einen Thread je CPU, jeder reserviert
  sonst 64 MB Arena. Eigene Konstante mit derselben Begründung wie bei der Sandbox, kein Import aus einem anderen Plugin.
- Zeitgrenze `CHILD_TIMEOUT_SECONDS` (120): danach wird der Kindprozess beendet; auch beim Abbruch des Werkzeugaufrufs.
- stdout des Kindprozesses ist eine Kopie des echten stdout, Dateideskriptor 1 zeigt auf stderr: OpenCascade schreibt
  seine Meldungen auf C-Ebene nach stdout und würde sonst das JSON zerstören.
- Stirbt der Kindprozess (Signal, Exit-Code, Zeit, Speicher), meldet das Werkzeug für diese Datei: was geschah (z. B.
  „killed by signal SIGSEGV“), die geltenden Grenzen und die letzten Zeilen von stderr. Der Server läuft weiter.
  Eine Datei, die OpenCascade ohne Fehler, aber leer liest (keine STEP-Datei), und eine abgeschnittene STL meldet der
  Kindprozess selbst mit dem Grund.

## Einstellungen

In `settings.json` neben dem Modul (gitignoriert, Formular in der Plugin-Verwaltung; ein leerer Wert ist die Vorgabe,
die Vorgaben stehen in `settings.py`):

| Schlüssel | Vorgabe | Wirkung |
|-----------|---------|---------|
| `PART_CHECK_BUILD_X_MM`, `_Y_MM`, `_Z_MM` | 350, 350, 400 | Bauraum; der Code vergleicht damit die Maße. Steht auch in der Anleitung |
| `PART_CHECK_OVERHANG_ANGLE_DEG` | 45 | Überhangwinkel von der Senkrechten; der Code misst damit, steht auch in der Anleitung |
| `PART_CHECK_NOZZLE_MM` | 0,4 | nur in der Anleitung (Wand nie unter zwei Düsenbreiten) |
| `PART_CHECK_MIN_WALL_MM` | 1,2 | nur in der Anleitung |
| `PART_CHECK_CLEARANCE_MM` | 0,2 | nur in der Anleitung (Passungsspiel je Seite) |

Die Anleitung enthält Platzhalter (`{nozzle}`, `{double_nozzle}`, `{min_wall}`, `{clearance}`, `{overhang_angle}`,
`{build_x}`, `{build_y}`, `{build_z}`), die `get_prompt_instructions` mit den Einstellungen füllt;
`tests/test_part_check.py` prüft, dass beide Sprachen dieselben benutzen und jede Einstellung irgendwo gelesen wird.

## Beschreibungen und Anleitung

Beschreibung und Parameter für das Modell: `prompts/tools/measure_part.txt` und `measure_part.params.json`. Anleitung
(Werte nennen, Soll gegen Ist, FDM-Konstruktionsregeln): `prompts/de/measure_part.txt` und `prompts/en/measure_part.txt`.

## Installation

`requirements.txt` des Plugins: `build123d==0.13.0` und `cadquery-ocp-novtk==8.0.1.1.0` (OpenCascade ohne VTK);
dieselben Pins wie bei der Sandbox, `tests/test_plugin_installation.py` erlaubt dieselbe Version in zwei Plugins.
numpy kommt vom Kern.
