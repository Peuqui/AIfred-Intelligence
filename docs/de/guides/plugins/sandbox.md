# Sandbox Plugin

> **English version:** [sandbox.md](../../../en/guides/plugins/sandbox.md)

**Datei:** `aifred/plugins/tools/sandbox/` — die Werkzeuge in `__init__.py`, die Ausführung in bubblewrap in
`execution.py`, der Prüf-Browser in `browser_render.py`, ihre Grenzen in `config.py` (seit Paket 6a, 01.12.2026; vorher
lagen Ausführung und Rendern im Kern). Kern bleibt der Ausgabeordner der Sitzung (`aifred/lib/chat_output.py`: Namen und
URLs der Dateien, die Marker-Zeilen `OUTPUT_HTML_URL`/`OUTPUT_IMAGE_URL`, welche Datei eine URL meint, die Beschreibung
der Bildschirmfotos), den auch andere Plugins, Kanäle und der Teilauftrags-Kern nutzen.

Isolierte Python-Code-Ausführung in einem mit bubblewrap abgesicherten
Subprocess — für Berechnungen, Datenanalyse, Simulationen und (interaktive)
Visualisierungen.

## Tools

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `execute_code` | Python-Code ausführen; `data/documents/` **read-only** gemountet | WRITE_DATA |
| `execute_code_write` | Python-Code ausführen mit **Schreibzugriff** auf `data/documents/` | WRITE_DATA |
| `render_html` | Eine vom Sandbox-Lauf erzeugte HTML-Seite (`OUTPUT_HTML_URL`) im Headless-Browser rendern und prüfen (Konsolenmeldungen, Screenshot, optional Klick-/Eingabe-Aktionen und `evaluate`: liest Werte per JavaScript-Ausdruck aus der laufenden Seite, etwa Positionen und Abstände, um eine Simulation nachzurechnen statt nach Bildern zu urteilen; `{"click": "<css>", "force": true}` überspringt die Stabilitätsprüfung, die auf animationsschweren Seiten sonst scheitert; nur HTML-Seiten, kein Bild) | WRITE_DATA |

Beide Tools teilen sich dieselben Parameter und laufen in derselben Sandbox — sie
unterscheiden sich nur darin, ob das Dokumente-Verzeichnis beschreibbar ist. Die
Function-Calling-Pipeline filtert nach Tier: Kontexte unterhalb von WRITE_DATA sehen
kein Sandbox-Tool, Kontexte unterhalb von WRITE_SYSTEM nur `execute_code`.

### Parameter

| Parameter | Typ | Pflicht | Beschreibung |
|-----------|-----|---------|--------------|
| `code` | string | ja | Auszuführender Python-Code |
| `description` | string | nein | Kurze Beschreibung des Codes (für Logging / UI-Status) |

## Sandboxing

Der Code läuft in einem Subprocess, der mit **bubblewrap (`bwrap`)** und
`--unshare-all` sowie `--new-session` gekapselt ist:

- **Kein Netzwerkzugriff** — der Netzwerk-Namespace wird abgetrennt
- **Kein Dateisystemzugriff** außer `/usr`, einzelnen Dateien aus `/etc` (Zeitzone, Schriften,
  Zertifikate …, read-only), ein privates `/tmp`, der venv-Interpreter + site-packages
  (read-only) und das Arbeitsverzeichnis des jeweiligen Laufs
- **Leere Umgebung:** bubblewrap startet ohne Umgebung (`env={}`), der Code sieht nur die
  Variablen, die `execution.py` des Plugins selbst setzt (`HOME`, `PATH`, `PYTHONPATH`, Thread-Grenzen …).
  AIfreds eigene Umgebung trägt die Geheimnisse der `.env`. Es reicht nicht, nur die Umgebung des
  Kindes zu leeren (`--clearenv`): bubblewrap bleibt als Prozess 1 in der Sandbox, und dessen
  `/proc/1/environ` kann der Code lesen (bis 22.11.2026 offen)
- **Erzeugte Dateien ohne Verweise:** Nach dem Lauf sammelt AIfred nur echte `.png`- und `.html`-Dateien
  aus dem Arbeitsordner ein, keine Symlinks; ein Verweis auf eine Datei des Rechners würde sonst außerhalb
  der Sandbox gelesen und in die Ausgabe der Sitzung kopiert (bis 22.11.2026 offen)
- **Prüf-Browser (`render_html`) nur im eigenen Bereich:** Die Seite lädt Dateien nur aus ihrem Bereich
  (Dokumentenordner bzw. Ausgabeordner der Sitzung, `data/chat_output/`), dazu `data:`, `blob:` und die Bibliotheken unter
  `/vendor`; jede andere `file:`-Adresse, localhost und das Netz sind gesperrt. Vorher konnte Seiten-Skript
  (etwa eine `evaluate`-Aktion) auf jede Datei oder jeden lokalen Dienst springen und ihn auslesen
- **Ressourcen-Limits:** RAM via `RLIMIT_AS` (Default 4096 MB, Adressraum, nicht belegter Speicher) und eine Laufzeit
  von **120 Sekunden** nach der Uhr (`asyncio.wait_for`, `SANDBOX_TIMEOUT_SECONDS`, über
  `.env` einstellbar). Danach endet bubblewrap und mit ihm alles in der Sandbox, auch
  Kindprozesse; das Modell bekommt `TIMEOUT` gemeldet. Eine Grenze für die CPU-Zeit gibt
  es bewusst nicht: Sie zählt alle Rechen-Threads zusammen und beendete numpy mit vier
  Threads schon nach einem Viertel der Zeit, ohne Meldung. Core-Dumps deaktiviert;
  zusätzlich Obergrenze für eine einzelne geschriebene Datei
  (`RLIMIT_FSIZE`, `SANDBOX_MAX_FILE_SIZE_MB`) und für die Zahl der Kindprozesse
  (`RLIMIT_NPROC`, `SANDBOX_MAX_PROCESSES`)
- **Begrenzte Rechen-Threads:** `OPENBLAS_NUM_THREADS` und `OMP_NUM_THREADS` werden auf
  `SANDBOX_MATH_THREADS` gesetzt (Standard 4). Die Thread-Pools von numpy/scipy
  (OpenBLAS) sowie OpenCV und scikit-learn (OpenMP) reservieren Adressraum je Thread;
  mit einem Thread pro CPU sprengten sie `RLIMIT_AS` schon beim Import (`import cv2`
  stürzte ab). Mit der Begrenzung ist OpenCV importierbar. OpenCascade (build123d) hält sich nicht daran und
  startet einen Thread je CPU; deshalb begrenzt `MALLOC_ARENA_MAX` (`SANDBOX_MALLOC_ARENAS`, Standard 2) die
  Speicherbereiche von malloc, die sonst jeder Thread mit 64 MB Adressraum reserviert
- **Innerhalb der Sandbox:** Die Dokumente des Users erscheinen unter dem
  relativen Pfad `documents/` (read-only bei `execute_code`, read-write bei
  `execute_code_write`)

Ist `bwrap` nicht installiert, wird die Ausführung verweigert (kein Fallback).
Das `install.sh` des Plugins installiert es (Schritt 2g von `install-all.sh`), dazu Playwrights Chromium für
`render_html`; von Hand: `sudo apt install bubblewrap`.

## Output-Handling

- **stdout / stderr** werden an das Modell zurückgegeben (bei ~1 MB je
  abgeschnitten). Gib gewünschte Ergebnisse immer mit `print()` aus.
- **matplotlib-Plots** werden automatisch erfasst (`MPLBACKEND=Agg`) und als
  Bilder im Chat eingebettet.
- **Interaktives HTML/JS**: Jede `.html`-Datei im Arbeitsverzeichnis (z. B. plotly
  `fig.write_html("diagramm.html", include_plotlyjs=True)`) wird erkannt und als
  zugeklapptes iframe mit Link „Im Browser öffnen“ eingebettet, darunter
  zugeklappt ihr Quelltext. Das Modell soll eine Seite in genau eine Datei mit
  sprechendem Namen schreiben.
- Bei `execute_code_write` werden auch HTML-/Bild-Artefakte, die während des Laufs
  in `documents/` geschrieben werden, im Chat angezeigt.

Output-Dateien liegen pro Session unter `data/chat_output/{session_id}/` und
werden mit der Session aufgeräumt. Ihr Name ist `<Name>-<Prüfsumme>`, etwa
`fibonacci-15f0ff.html` (Plots `plot-…`, Screenshots `shot-…`): Eine korrigierte
Fassung bekommt eine neue Prüfsumme, ein Allerweltsname wie `index` überschreibt
keine andere Seite, und dieselbe Seite unter zwei Namen erscheint im Chat nur
einmal. Plots und Screenshots sind ebenfalls
zugeklappt.

## Verfügbare Libraries

Die Sandbox führt den Interpreter von AIfreds eigenem venv aus (nur lesend, ohne
Netzwerk): importierbar ist, was dort installiert ist — Nachinstallieren aus einem Lauf
heraus geht nicht. Die Python-Standardbibliothek ist immer da.

Welche Bibliotheken dem Modell in der Tool-Beschreibung genannt werden, steht in
`aifred/plugins/tools/sandbox/prompts/tools/sandbox_libraries.json`
(`{"modulname": "Beschreibung für das Modell"}`). Genannt werden nur Einträge, die im venv
wirklich installiert sind (`importlib.util.find_spec`); die Liste sagt, was die Sandbox hat,
nicht was sie haben könnte. Neue Bibliothek: ins venv installieren, dann in die Datei
eintragen.

Aktuelle Kandidaten: `numpy`, `pandas`, `scipy`, `sympy`, `mpmath`, `build123d` (OpenCascade),
`sklearn`, `matplotlib`, `seaborn`, `plotly`, `networkx`, `PIL` (Pillow), `cv2` (OpenCV),
`skimage` (scikit-image), `pymupdf`, `docx` (python-docx), `openpyxl`, `xlsxwriter`, `pptx`
(python-pptx), `lxml`, `yaml` (PyYAML), `tabulate`, `dateutil` (python-dateutil), `pytz`.

## Konfiguration

Defaults in `aifred/plugins/tools/sandbox/config.py` (die ersten vier über `.env` einstellbar):

- `SANDBOX_TIMEOUT_SECONDS` = 120
- `SANDBOX_MAX_RAM_MB` = 4096
- `SANDBOX_MAX_FILE_SIZE_MB` = 512
- `SANDBOX_MAX_PROCESSES` = 64
- `SANDBOX_MATH_THREADS` = 4
- `SANDBOX_MALLOC_ARENAS` = 2
- `SANDBOX_WORK_DIR` = `/tmp/aifred_sandbox`
- `BROWSER_RENDER_*`, `BROWSER_CONSOLE_IGNORE_PATTERNS`: Prüf-Browser (`render_html`)

Im Kern (`aifred/lib/config.py`), weil der Ausgabeordner Kern ist:

- `CHAT_OUTPUT_DIR` = `data/chat_output/`
