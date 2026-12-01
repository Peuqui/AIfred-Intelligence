# Vigilantia (Kamera-Plugin)

> **English version:** [vigilantia.md](../../../en/guides/plugins/vigilantia.md)

**Datei:** `aifred/plugins/tools/vigilantia/`

Das Plugin Vigilantia sind AIfreds Augen. Es lässt den Assistenten auf
angeschlossene Webcams und andere Bildquellen zugreifen, Fotos machen, ein VLM
das Gesehene beschreiben lassen, eingelernte Gesichter erkennen und eine
kontinuierliche Hintergrund-Überwachung laufen lassen, die Bewegungs- und
Gesichts-Ereignisse in einer dauerhaften Chronik festhält.

Der ganze Kamera-Code liegt im Ordner des Plugins (seit Paket 5c-4, 01.12.2026; vorher unter `aifred/lib/`):
`tools.py` ist das Plugin selbst (die Werkzeuge und was es dem Kern meldet; `__init__.py` reicht es der Registry erst auf Nachfrage, damit der Gesichts-Arbeitsprozess beim Start nicht das ganze Plugin lädt), daneben `frame_sources/` (Capture),
`vision_filters/` (Bewegung, InsightFace-Gesichter, YOLO-Personen, Zonen), `vision_watcher` (Supervisor der
Watch-Hintergrundaufgabe), `vision_store` (die SQLite-Datenbank), `api/` (die Endpunkte `/api/vigilantia/…`),
`config.py` (seine Konstanten: Name, Datenpfade unter `data/vigilantia/`, Standardwerte; „`config.py`“ meint in
diesem Text diese Datei), `prompts/<lang>/camera/` (die Prompts der Kamera-Beschreibungen) und `i18n.json` (seine
Texte). Aus dem Kern nimmt es dessen Schnittstellen (Plugin → Kern ist erlaubt), der Kern kennt es nicht: die
Bildbeschreibung, die auch der Chat nutzt (den VLM-Call `vision_analyzer`, wer beschreibt `vision_routing` nach der
Beschreiber-Liste `describer_list`, das Bildmodell `image_model`/`vision_prewarm`, `image_describe`, `frame.py`, die
Hilfen für Bilddateien und Upload-Pfade `vision_utils`), den Alarmbus (`alert_bus`, `envelope`), die GPU-Freigabe
(`gpu_release`, `nvidia_smi`, `vision_gpu_select`), die Plugin-Schnittstelle (`plugin_base`, `plugin_registry`,
`function_calling`, `bubble`, `upload_files`, `security`), Zugangsdaten (`credential_broker`), Ablehnungen
(`user_error`) und allgemeine Helfer (`config`, `logging_utils`, `prompt_loader`, `formatting`, `atomic_write` …).

Der Watcher selbst ist nur Lebenszyklus und Verdrahtung. Seine Bausteine
(jeweils ein Modul im Ordner des Plugins):

| Modul | Aufgabe |
|---|---|
| `vision_watch_types` | `WatchConfig`, `WatchStatus`, `EdgeAiConfig` (Standardwerte aus `config.py`) |
| `vision_frames` | frischestes Frame, Vorlauf-Ringpuffer, Takt-Iterator für die Zyklen |
| `vision_output` | Ausgabekette: Schwärzen (DSGVO) → Overlay-Stempel → Speichern |
| `vision_detect` | Gesichts-, Personen-, Kategorie-Detektor + ein Recognizer pro Prozess |
| `vision_recorder` | Ereignisse schreiben (Gesicht, Person, Edge-Klasse, Motion), Cluster-IDs, Live-Bus |
| `vision_faces` | Gesichtserkennung eines Frames inkl. Bündelung der Meldungen je Band |
| `vision_motion` | Motion-Pfad (MOG2 → Gesicht/Person) |
| `vision_edge_source` + `vision_edge_onvif` | Ereignisquelle der Kamera-Erkennung (Protokoll, Reolink-Abfrage, ONVIF-Abonnement) |
| `vision_edge_ai` | Edge-AI-Pfad: Trigger-Zyklus und Reaktion (Snap, Bestätigung, Alerts, Vorlauf) |
| `vision_burst` | Face-Hunt-Burst nach einem Personen-Trigger |
| `vision_continuous_vlm` | Dauer-VLM des Live-Teleprompters |
| `vision_settings` | Zugriff auf die `settings.json` des Plugins (neben dem Modul im Plugin-Ordner) |
| `camera_utils` | Ordner der Bilder und Filme, Einstellungen je Kamera (Auflösung, Briefing, Alias, Name), Overlay-Stempel, JPEG-Helfer |
| `camera_prompts` | Prompt-Bausteine der Kamera-Beschreibungen (Stempel, IR, Personen, Anzahl, Live, Ereignisse) |

Ein zentraler Designpunkt: **Wer beschreibt, entscheidet die Beschreiber-Liste**
([vision-routing.md](../../architecture/vision-routing.md)): Modelle anderer Rechner, dieser Rechner
(das Vision-LLM über sein `-visiond`-Profil neben dem Chat-Modell, Ollama nur als optionaler
Seitenkanal) und das geladene Hauptmodell, wenn es selbst sieht. Automatische Wege verdrängen nie
das laufende Chat-Modell, nur eine ausdrückliche Bitte darf es.

## Tools

Die Tools werden dem LLM nur präsentiert, wenn das Plugin eingeschaltet ist; abgeschaltet
sieht der Assistent es gar nicht.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `vigilantia_list_sources` | Alle registrierten Bildquellen (Webcams, IP-Kameras) mit Verfügbarkeit, Auflösung und konfiguriertem Kontext auflisten. | READONLY |
| `vigilantia_rescan_sources` | System nach neu angeschlossenen/entfernten Bildquellen neu durchsuchen (z.B. eine gerade eingesteckte Webcam). | READONLY |
| `vigilantia_capture` | Foto oder Film einer Quelle aufnehmen, in die aktuelle Session gespeichert, durch die Ausgabekette (Schwärzungs-Maske der Zone, Zeitstempel). Ohne `duration_s`: ein Foto (`image_url`). Mit `duration_s`: alle `interval_s` Sekunden ein Bild, in Echtzeit zu einem MP4 zusammengesetzt (`film_url`, `data/vigilantia/recordings/<Quelle>/<Datum>/`, gleiche Aufbewahrungsfrist wie die Burst-Filme), der Film spielt im Chat. Grenzen in `config.py`: `VISION_RECORD_MAX_DURATION_S` (120 s), `VISION_RECORD_MIN_INTERVAL_S` (0,2 s). | READONLY |
| `vigilantia_analyze` | Bereits aufgenommene Kamerabilder oder einen Film vom VLM beschreiben lassen (nimmt nichts auf; Beschreiber nach Regel B). Nur Dateien aus den Ordnern des Plugins; ein Bild der Unterhaltung (Upload, Datei) beschreibt das Kern-Werkzeug `describe_image`, auch bei abgeschaltetem Plugin. Mehrere Bilder gehen als zeitliche Sequenz. Loggt ein `vlm_analysis`-Event. | READONLY |
| `vigilantia_enroll_face` | Snapshot der Quelle, prominentestes Gesicht erkennen und sein Embedding unter `name` speichern. Erneuter Aufruf mit bestehendem Namen hängt ein weiteres Embedding an (Multi-Winkel-Enrollment). | WRITE_DATA |
| `vigilantia_start_watch` | Kontinuierliche Hintergrund-Überwachung auf einer Quelle starten: nimmt Frames mit `fps` auf, erkennt Bewegung und (wenn aktiviert) führt Gesichtserkennung durch. Events landen in der Datenbank von Vigilantia. | WRITE_DATA |
| `vigilantia_stop_watch` | Laufende Überwachung auf einer Quelle stoppen. No-op, wenn nichts lief. | WRITE_DATA |
| `vigilantia_list_active_watches` | Aktuell laufende Watch-Tasks mit Zählern pro Watch (gesehene Frames, Motion-Events, Face-Events) auflisten. | READONLY |
| `vigilantia_query_events` | Vergangene Events (`motion` / `face_known` / `face_unsure` / `face_unknown` / `vlm_analysis`) abfragen, filterbar nach Quelle, Event-Typ und Zeitfenster. Mit `describe=true` werden fehlende Szenenbeschreibungen für das abgefragte Fenster vorab per VLM erzeugt (Cluster-Analyse, siehe unten). | READONLY |

### Tool-Parameter

- **`vigilantia_capture`** — `source_id` (Pflicht), `duration_s` (Standard `0`: ein Foto; sonst ein Film dieser Länge),
  `interval_s` (nur beim Film, Standard `0.5`). `film_url` und `image_url` gehen an `vigilantia_analyze`; für einen Film
  bekommt das Modell gleichmäßig verteilte Einzelbilder (`VISION_DESCRIBE_MAX_FRAMES`, 10), ein Film geht allein in den
  Aufruf. Die Burst-Filme eines Vorkommnisses nennt `vigilantia_query_events` als `film_urls` (je Linse `wide`, `zoom` eine Liste, ein Film je Burst); sie verschwinden
  mit dem letzten gelöschten Ereignis ihres Vorkommnisses. Ein Ereignis nach einem Burst hat kein Einzelbild mehr
  (`image_url` und `zoom_image_url` leer); sein Bild lebt in den Filmen, und seine Beschreibung hängt die Bubble an
  den gezeigten Film.
- **`vigilantia_analyze`** — `image_urls` (Pflicht: URL(s) von `vigilantia_capture` oder `vigilantia_query_events`, oder ein Film allein; eine andere URL lehnt es mit dem Hinweis auf `describe_image` ab), `prompt` (optional; ohne ihn gilt die allgemeine Standardfrage
  `prompts/<sprache>/vision/default_question.txt`, dieselbe wie bei Bildern im Chat), `source_id` (optional; wendet das Kamera-Briefing an).
  Die Beschreibung hat keine Längengrenze, ihre Grenze ist der Kontext des Modells. Wiederholt ein Modell denselben Satz
  `REPETITION_GUARD_REPEATS`-mal (3), schließt der Aufruf den Strom und behält den Text bis zur Wiederholung
  (`lib/repetition_guard.py`, `vision_analyzer._stream_completion`); das Log meldet es.
- **`vigilantia_enroll_face`** — `name` (Pflicht), `source_id` (Pflicht), `notes`
  (optional).
- **`vigilantia_start_watch`** — `source_id` (Pflicht), `fps` (optional; Standard aus
  den Settings), `run_face_detect` (optional; Standard aus den Settings).
- **`vigilantia_stop_watch`** — `source_id` (Pflicht).
- **`vigilantia_query_events`** — `source_id`, `event_type`, `since_hours`, `limit`
  (Standard `50`, gedeckelt bei `500`), `describe` (bool, Standard `false`) — alle
  optional.

Auflösung pro Kamera und ein statisches „Briefing" (Prompt-Kontext) werden bei
jedem Call aus dem `vision_store` gelesen; gesetzt wird das über das
Live-Preview-Popup in der UI. Das Briefing wird dem Analyze-Prompt vorangestellt,
damit das VLM den statischen Kontext („Eingang, Tür mit Briefkasten") vor der
variablen Anweisung sieht.

## Snapshot vs. Analyze vs. Watch

Das Plugin nutzt eine Kamera auf drei Arten:

1. **Snapshot** — ein Frame holen, optional in die Session speichern. Keine
   Modell-Inferenz. Schnell.
2. **Analyze** — 1–10 Frames holen und das VLM laufen lassen. Liefert einen
   Beschreibungstext plus VLM-Statistiken (TTFT / Inferenz / Tokens-pro-Sekunde),
   die die Chat-Bubble als ausklappbares `<vlm_output>` mit Metrik-Footer
   rendert. Das analysierte Frame erscheint in der Bubble an der Stelle des
   Turns, an der analysiert wurde, damit man sieht, was das VLM gesehen hat; eine
   Serie aus Snapshot zeigt alle Frames, jedes Bild je Turn einmal. Jeder Analyze-Call wird als `vlm_analysis`-Event
   geloggt.
3. **Watch (Vigilantia scharf)** — eine kontinuierliche Hintergrundaufgabe.
   Siehe unten.

## Kamera-Quellen (USB & RTSP/IP)

Bildquellen sind als `FrameSource`-Plugins unter `aifred/plugins/tools/vigilantia/frame_sources/`
organisiert und in einer Registry registriert. Jeder Typ bringt eine
`discover()`-Funktion mit; `rescan()` ruft alle erneut auf (z.B. nach dem
Einstecken einer Webcam).

- **USB-Webcams** (`v4l2_source`) — werden automatisch erkannt (`/dev/video*`)
  und ohne Konfiguration registriert.
- **RTSP-/IP-/WLAN-Kameras** (`rtsp_source`) — werden über die `settings.json`
  konfiguriert (Schlüssel `rtsp_cameras`), nicht auto-gescannt. Pro Eintrag:

  ```json
  "rtsp_cameras": [
    {"name": "TrackMix", "host": "192.168.1.50", "port": 554,
     "path": "Preview_01_sub", "cred": "trackmix"}
  ]
  ```

  In der `settings.json` stehen **keine Zugangsdaten**. User und Passwort
  kommen über den **CredentialBroker** (`rtsp_<cred>` → Umgebungsvariablen
  `RTSP_<CRED>_USER` / `RTSP_<CRED>_PASSWORD` in der `.env`). Die fertige
  `rtsp://user:pass@host:port/path`-URL wird erst beim Verbindungsaufbau lokal
  gebaut und nie geloggt, gespeichert oder an das LLM gegeben — Konsumenten
  sehen nur den Anzeigenamen. Ohne `cred` wird ohne Authentifizierung
  verbunden; bei gesicherter Kamera schlägt das fail-closed fehl (kein Bild).

### Kamera-Capabilities (optionale `rtsp_cameras`-Felder)

Der Kern ist **capability-getrieben, nicht modell-getrieben**: Welche
Fähigkeit eine Kamera hat, steht als Feld in ihrem `rtsp_cameras`-Eintrag —
der Code verzweigt nie auf einen Modellnamen, sondern auf diese Felder. Eine
neue Kamera (anderes Modell, andere Marke) wird damit zum Config-Eintrag, nicht
zur Code-Änderung.

| Feld | Bedeutung | Wirkung im Kern |
|------|-----------|-----------------|
| `profile` | `webcam` (Default) oder `ai_camera` | `ai_camera` → On-Device-Erkennung triggert (Edge-AI-Trigger statt MOG2); siehe [KI-Kameras](#ki-kameras-edge-ai) |
| `snap_channel` | Kanal-Index für die Snap-API (frisches Vollbild ohne RTSP-Puffer) | Snapshot-Tool + Multipose-Preview holen darüber ein lag-freies Standbild; fehlt das Feld → gepufferter RTSP-Hub |
| `face_channel` | Kanal des Zoom-/Tele-Objektivs (Dual-Lens-Kameras) | Gesichts-Enrollment + Gesichtserkennung snappen diesen Kanal (mehr Gesichts-Pixel) |
| `api_port` | Port der Kamera-HTTP-API (Snap/Edge-AI), z.B. `443` | Verbindungsaufbau der Snap-/AI-Calls |
| `onvif_port` | ONVIF-Port (PTZ-Steuerung), z.B. `8000` | [PTZ-Steuerung](#ptz-steuerung-onvif) |
| `ptz` | `true`, wenn schwenk-/neigbar | aktiviert PTZ-Pfad |

Beispiel einer Dual-Lens-PTZ-KI-Kamera (Weitwinkel + Zoom auf einem Kopf),
hier als **zwei Quellen** desselben Geräts — Weitwinkel für Übersicht/VLM,
Zoom als eigene Quelle für Detailaufnahmen:

```json
"rtsp_cameras": [
  {"name": "Hauseingang", "host": "192.168.0.251", "port": 554,
   "path": "h264Preview_01_sub", "cred": "reolink", "ptz": true,
   "onvif_port": 8000, "profile": "ai_camera", "api_port": 443,
   "face_channel": 1, "snap_channel": 0},
  {"name": "Hauseingang Zoom", "host": "192.168.0.251", "port": 554,
   "path": "h264Preview_02_main", "cred": "reolink",
   "api_port": 443, "snap_channel": 1}
]
```

Die marken-spezifische Snap-/AI-Implementierung (aktuell Reolink) sitzt
gebündelt in `plugins/tools/vigilantia/vision_snap.py` (on-demand Snaps, SSOT) bzw. `plugins/tools/vigilantia/reolink_ai.py`
(Edge-AI-API) — der einzige Dispatch-Punkt, an dem später eine zweite Marke
als zusätzlicher Treiber andockt, ohne die Aufrufer zu ändern.

## Bewegungserkennung

Die Bewegungserkennung nutzt OpenCVs `BackgroundSubtractorMOG2` (Mixture of
Gaussians), ein zustandsbehafteter Detektor pro Quelle. Jedes Frame wird in
Graustufen mit leichtem Gaussian-Blur reduziert, um JPEG-Quantisierungsrauschen
zu dämpfen; die Foreground-Maske liefert dann eine `area_ratio` (Anteil
geänderter Pixel) und die Bounding-Box der größten Kontur.
`motion_min_area_ratio` filtert Mikrorauschen heraus (Wind im Baum,
Kompressionsartefakte), und `motion_warmup_frames` ignoriert die ersten Frames,
während sich das Hintergrundmodell stabilisiert. Reine CPU, ~5–15 ms pro Frame
bei 640×480.

Mit einer **Zonen-Maske** (siehe unten) wird die Foreground-Maske vor der
Auswertung auf die beobachtete Zone beschränkt und der Schwellwert relativ zu
deren Pixelzahl berechnet.

## Zonen-Masken (ignorieren / schwärzen / ROI)

Pro Kameraquelle lässt sich eine **Zonen-Maske** malen, die Bewegungserkennung
und gespeicherte Bilder beeinflusst. Die Maske ist ein Raster (z.B. 48×36), pro
Zelle vierwertig — die drei Typen lassen sich beliebig in einem Bild mischen:

- **rot — Bewegung ignorieren:** Bewegung in der Zone löst keinen Trigger aus
  (z.B. wackelnde Bäume). Das Bild bleibt unverändert sichtbar und gespeichert.
- **schwarz — Pixel schwärzen (DSGVO):** die Pixel werden geschwärzt, bevor das
  Bild gespeichert *und* bevor es ans VLM gegeben wird — öffentlicher Raum
  (Straße, Nachbargrundstück) landet nie auf der Platte. Bewegung wird dort
  ebenfalls unterdrückt.
- **grün — Region of Interest (ROI):** sobald grüne Zellen existieren, wird
  Bewegung **ausschließlich** dort ausgewertet, alles andere ignoriert. Grün
  hat Vorrang vor Rot. ROI wirkt nur auf die Bewegungserkennung — das VLM
  bekommt weiter das Vollbild minus Schwärzung (Kontext).

**Schwellwert relativ zur beobachteten Fläche:** `motion_min_area_ratio` (z.B.
2 %) bezieht sich auf die **unmaskierte** Fläche, nicht auf das Gesamtbild —
Wegmaskieren großer Bereiche senkt also nicht die Empfindlichkeit im Rest.

**Editor:** In den Einstellungen von Vigilantia öffnet pro Quelle der Button „Zonen-Maske
bearbeiten" (🗺️ an der Kamerakarte) einen Dialog (`ZoneEditor.vue`). Er zeigt das **Live-MJPEG-Bild** als
Hintergrund; darüber malt man mit dem Pinsel (linke Maustaste malt den
gewählten Typ, rechte radiert; Pinselgröße und Rasterfeinheit per Slider).
Speichern schreibt die Maske nach `zone_masks[<source_id>]` der `settings.json`
und greift **sofort im laufenden Watcher** (Live-Reload, kein Neustart nötig).
Der Haken „Maske aktiv" ist ein Gesamt-Schalter für die schnelle Gegenprobe:
aus = die Maske bleibt gespeichert, wirkt aber nicht.

Implementierung: `aifred/plugins/tools/vigilantia/vision_filters/zone_mask.py` (Modell + Anwendung),
angewandt im `MotionDetector` (Bewegung) und in `vision_output` (Schwärzung
vor Speichern/VLM).

## PTZ-Steuerung (ONVIF)

Für schwenk-/neig-/zoombare IP-Kameras gibt es einen minimalen ONVIF-Client
(`aifred/plugins/tools/vigilantia/ptz_control.py`, rohes SOAP über `requests`, keine zusätzliche
Abhängigkeit): `continuous_move` / `stop` / `absolute_move` / `goto_preset`
plus `nudge` und `aim_at_offset` (grobes „folge der Bounding-Box"). Auth läuft
wie bei RTSP über den CredentialBroker; konfiguriert wird über dieselben
`rtsp_cameras`-Einträge (`ptz: true`, optional `onvif_port`, Standard 8000).

**Bedienung in der Live-Ansicht:** Bei Kameras mit `ptz: true` liegt oben rechts
im Live-Bild ein Steuerkreuz (Richtungen, Zoom ±, in der Mitte die
Ausgangsposition) mit drei Geschwindigkeitsstufen Fein / Mittel / Schnell
(Standard Fein, `VISION_PTZ_SPEEDS` in `config.py`). Gedrückt halten fährt den
Kopf, Loslassen oder Verlassen der Taste hält an; ein Tipp fährt mindestens
`VISION_PTZ_MIN_MOVE_SEC` (0,15 s), auf der Stufe Fein also nur ein kleines Stück.
Solange die Taste gehalten wird, meldet die Seite alle 0,4 s „noch gedrückt"
(Herzschlag) und hält den Kopf in Bewegung. Als Sicherheitsabschaltung stoppt er
`VISION_PTZ_DEADMAN_SEC` (1 s) nach dem letzten Lebenszeichen, auch wenn das
Loslassen den Server nie erreicht. Die Steuerung läuft über den `PtzDriver`
(`ptz_driver`) in `ptz_control.py`; `nudge` und `aim_at_offset` sind für eine
spätere „folge der Bounding-Box"-Logik vorbereitet.

## Watch-Modus (Vigilantia scharf)

`vigilantia_start_watch` startet eine Hintergrundaufgabe, die Frames mit den
konfigurierten `fps` aufnimmt, Bewegungserkennung durchführt und — wenn
`run_face_detect_on_motion` gesetzt ist — bei Motion-Events Gesichtserkennung
und -abgleich ausführt. Die Events fließen in die Datenbank von Vigilantia:

- **`motion`** — Bewegung über dem Flächen-Schwellwert (trägt `area_ratio` +
  Bbox).
- **`face_known` / `face_unsure` / `face_unknown`** — Gesicht erkannt und (nicht)
  einer eingelernten Person zugeordnet.
- **`vlm_analysis`** — wenn kontinuierliche/Bewegungs-VLM aktiviert ist, aus
  einem manuellen `vigilantia_analyze`-Call oder aus der Cluster-Analyse
  (Bulk-Beschreibung, siehe unten). Der beschreibende Text steht im Feld
  `classification.description`.

`min_event_interval_sec` entprellt Events, damit ein einzelner Passant das Log
nicht überflutet. Event-Frames werden bei `save_event_frames=true` auf die
Platte gespeichert, sodass die Chronik-Einträge ein Thumbnail tragen.

## KI-Kameras (Edge-AI)

Kameras mit `profile: ai_camera` (siehe [Capabilities](#kamera-capabilities-optionale-rtsp_cameras-felder))
erkennen Person/Fahrzeug/Tier **on-device**. AIfred reagiert auf diese
Erkennung statt selbst MOG2/YOLO über den Stream laufen zu lassen — die
Kamera ist der billige Vorfilter, der nur bei einem Treffer aufweckt.

**Ereignisquelle** (`watch.edge_ai_event_source`, Standard `onvif`):

* `onvif` — AIfred abonniert die ONVIF-Ereignisse der Kamera (PullPoint,
  `PeopleDetect` / `VehicleDetect` / `DogCatDetect`). Die Kamera meldet selbst,
  es gibt keine Dauerabfrage; das Abonnement wird alle 2 Minuten erneuert und
  bei einem Abbruch mit Backoff neu aufgebaut (Warnung im Log). Die reine
  Pixel-Bewegung der Kamera wird bewusst ignoriert: sie kam in der Messung
  nicht vor der Person und löst auch bei Laub und Schatten aus.
* `poll` — `GetAiState` der Reolink-API im Takt `edge_ai_poll_interval_sec`
  (Standard 0,5 s). Für Kameras ohne ONVIF-Erkennungsereignisse.

Beide liefern dasselbe Protokoll (`EdgeAiEventSource`): steigende Flanke je
Klasse und die Auskunft, ob eine Klasse gerade aktiv ist (der Burst läuft, solange
die Person gemeldet wird). Die Kamera beendet die Personenmeldung nach etwa
10 s Stillstand, deshalb ist der Burst-Nachlauf 20 s (`burst_linger_sec`).

**Reaktion** (`EDGE_AI_REACT` in `config.py`, pro Klasse): Welche Kamera-Klassen
lösen bei AIfred überhaupt etwas aus? Eine Klasse mit `False` wird verworfen,
bevor der Ablauf beginnt: kein Snap, keine YOLO-Prüfung, kein Ereignis, kein Alarm.

| Klasse | Default | Bedeutung |
|--------|---------|-----------|
| `person` | `True` | AIfred reagiert |
| `vehicle` | `False` | AIfred reagiert nicht: YOLO bestätigte Fahrzeuge der Kamera-Meldung kaum noch (ferne/kleine Autos). Der Bildbeschreiber beschreibt Fahrzeuge weiterhin, wenn er auf einem Bild welche findet. |
| `animal` | `True` | AIfred reagiert |

Mit `vehicle: True` läuft die Fahrzeug-Meldung wieder durch den unten beschriebenen
Ablauf.

**Trigger, Befund und Meldung:** Die On-Device-KI feuert großzügig (besonders im
IR-Nachtbild halluziniert sie Personen aus Stuhl/Wäsche/Schatten), YOLO wiederum
übersieht dunkle, verwackelte oder ferne Personen. Beides ist unsicher, deshalb
**verwirft AIfred keine Kamera-Meldung einer Klasse, auf die er reagiert**: Ein
Kamera-Trigger ist dann immer ein Ereignis mit Alarm. AIfreds eigener Detektor liefert den **Befund** dazu, der mit
der Meldung zur Auswertung geht (Bildbeschreiber und Alfred prüfen das Bild).
Nicht bestätigte Trigger stehen mit `detector: edge_ai_unconfirmed` in der
Chronik, im Alarmtext („Von der Kamera gemeldet, vom Bilderkenner (YOLO) nicht
bestätigt.") und als Warnung im Journal.

**Confirmation-Policy** (`EDGE_AI_CONFIRM` in `config.py`, pro Klasse) sagt, ob
unser YOLO die Klasse prüft:

| Klasse | Default | Bedeutung |
|--------|---------|-----------|
| `person` | `True` (prüfen) | YOLO zählt die Klasse; ohne Treffer läuft die Meldung als „unbestätigt" weiter |
| `vehicle` | `True` (prüfen) | dito; wirkt nur, wenn `EDGE_AI_REACT["vehicle"]` an ist |
| `animal` | `False` (vertrauen) | der Kamera glauben — Nano-YOLO ist bei kleinen/fernen Tieren schwach; keine Prüfung, kein Zusatz im Text |

Bei `True` läuft pro Bild EINE multi-class YOLO-Inferenz (`detect_category_counts`,
NMS pro Klasse): auf dem Weitwinkelbild UND, sofern vorhanden, auf dem Zoom-Bild
(die Zoom-Linse sieht ein nahes, verwackeltes Subjekt oft schärfer); je Klasse
zählt das bessere Ergebnis. Es liefert die **Stückzahl** für die Meldung
(`person`/`vehicle` exakt gezählt; ohne Treffer mindestens 1 Person). `animal`
bleibt kamera-vertraut und ohne Stückzahl. Der Face-Hunt-Burst läuft bei jeder
gemeldeten Person.

**Dual-Lens-Snap:** Auf einen Trigger werden Weitwinkel + Zoom (sofern
`face_channel` gesetzt) FRISCH und parallel über die Snap-API geholt — mit
gemeinsamem Zeitstempel, kein RTSP-Pufferlag. Davor liegt eine **Settle-Zeit**
(`edge_ai_settle_sec`, Default 1,0 s, SSOT `VISION_EDGE_AI_SETTLE_SEC` in `config.py`), die dem
PTZ-Kopf Zeit gibt, das Subjekt zu zentrieren, bevor das Bild gezogen wird.

**Aggregierte Meldungen:** Alle Gesichter eines Vorkommnisses werden pro Band
zu EINER Meldung zusammengefasst — `face_known` nennt ALLE erkannten Namen
(ungedeckelt), `face_unknown`/`face_unsure` zählen. Bei sicherem Match
bekommt das VLM die Namen vorab, sodass es jede Person beim Namen nennt
(„Peuqui und Anna am Schreibtisch") statt „ein Mann mit Brille".

**Zeitfenster:** Pro Kamera lässt sich ein Aktiv-Fenster setzen
(`schedule_enabled` + `schedule_start`/`schedule_end`, über Mitternacht
korrekt). Ein `schedule_supervisor` (App-Lifespan) startet/stoppt die Watcher
an den Fenstergrenzen.

**Uhrzeitformat:** Aktiv-Fenster und Ruhezeit (`quiet_enabled` +
`quiet_start`/`quiet_end`) sind beide `"HH:MM"` (Standard Fenster 18:00 bis
08:00, Ruhezeit 22:00 bis 06:00); `vision_autostart.clock_minutes` ist der
einzige Leser, ein Stundenwert wie `22` wird von der API abgelehnt.

## Gesichtserkennung (InsightFace)

Detektion und Embedding laufen über **InsightFace `buffalo_l`**
(RetinaFace-Detection + ArcFace-Embedding in einem Pass). Beim ersten Aufruf
lädt InsightFace das Modell (~280 MB) nach `~/.insightface/models/buffalo_l/`.

InsightFace läuft in einem **eigenen Arbeitsprozess**
(`vision_filters/face_worker.py`), den die erste Erkennung startet; AIfred
reicht ihm jedes Bild über ein Socket-Paar und bekommt die Gesichter zurück.
Auf einer Karte sieht der Prozess nur diese Karte (`CUDA_VISIBLE_DEVICES` =
ihre UUID) und belegt dort rund 930 MiB. Zwei Gründe für den eigenen Prozess:

- **Die Karte lässt sich wirklich freiräumen.** GPU-Orc fragt AIfred wie die
  STT- und die TTS-Suite: `GET /api/gpu/holders` nennt das Element
  `face-worker` mit Karte und Speicher (laut nvidia-smi), `POST /api/gpu/release`
  beendet den Prozess und meldet `released` erst, wenn nvidia-smi ihn nicht mehr
  auf der Karte führt (sonst `failed`). Während einer Erkennung heißt die
  Antwort `busy`, mit `force` wird trotzdem beendet (die laufende Erkennung
  schlägt dann mit dem Grund fehl). Absicherung per
  `Authorization: Bearer <GPU_RELEASE_API_TOKEN>`. Im AIfred-Prozess selbst
  blieben nach dem Entladen 180 MiB CUDA-Kontext auf der Karte.
- **Ein Absturz von onnxruntime trifft AIfred nicht**: Die nächste Erkennung
  startet einen neuen Arbeitsprozess.

Der Arbeitsprozess kommt nie auf eine Karte, solange GPU-Orcs Ampel rot ist
(ein großes Modell lädt, oder die Karten werden freigehalten): Dann startet er
auf der CPU und zieht bei der ersten Erkennung nach Grün zurück auf die Karte.

Jedes erkannte Gesicht liefert ein 512-dim L2-normalisiertes Embedding. Der
Abgleich ist Cosine-Similarity (ein Dot-Product auf den normalisierten Vektoren),
bulk-vektorisiert mit NumPy. Eine Person kann **mehrere Embeddings** haben
(verschiedene Winkel / Beleuchtung) — der Recognizer macht Max-Pooling, sodass
die höchste Similarity *irgendeines* Embeddings dieser Person zählt. Zwei
Schwellwerte definieren drei Bänder:

- `similarity >= threshold_known` → **known** (bekannt)
- `threshold_unsure <= similarity < threshold_known` → **unsure** (bester
  Kandidat benannt, aber nicht sicher)
- unterhalb `threshold_unsure` → **unknown** (unbekannt)

Das „unsure"-Band existiert bewusst, damit ein Türsteher-Workflow Mehrdeutigkeit
als „unbekannt" behandeln kann statt als False-Positive.

## Personarium (Identitäten-Verwaltung)

Eingelernte Personen liegen in der `faces`-Tabelle der Datenbank (`VisionStore`). Das
**Personarium**-UI-Modal listet jede Identität mit Avatar (letzter Crop),
Embedding-Anzahl und Zeitpunkt der letzten Sichtung und erlaubt, eine Person
umzubenennen, zu löschen oder einzelne Embeddings zu entfernen; offene Gesichter
werden zugeordnet (und gelernt), verworfen oder neu erkannt. Die Regeln stehen in
`plugins/tools/vigilantia/personarium.py`; der Reiter Personen der Vue-Seite und die
REST-Endpoints unter `/api/vigilantia/face/*` nutzen sie gemeinsam.

`vigilantia_enroll_face` ist der LLM-zugewandte Single-Shot-Pfad. Erneuter Aufruf mit
bestehendem Namen hängt ein weiteres Embedding an dieselbe Person an —
iteratives Enrollment ist der vorgesehene Workflow.

## Multi-Pose-Enrollment

Für robuste Erkennung bei Kopfbewegung führt der **Multi-Pose**-UI-Assistent den
User durch mehrere Posen (Frontal / Links / Rechts / Oben / Unten). Jede Pose
wird einzeln aufgenommen — Anweisung → Live-Snapshot → Face-Detect → Embedding in
die Capture-Liste — und am Ende werden alle Embeddings als ein Sample-Bundle
geschrieben. Es kann eine neue Person anlegen oder mehr Posen zu einer
bestehenden Identität hinzufügen (aus dem Personarium gestartet). Die Pose-Info
dient nur der Anleitung; die Embeddings selbst sind pose-agnostisch und das
Pose-Label wird nicht in der DB gespeichert.

## Casus (Ereignis-Chronik)

**Casus** ist das Ereignis-Verwaltungs-UI-Modal: eine chronologische Liste aller
Ereignisse von Vigilantia (`motion` / `face_known` / `face_unsure` / `face_unknown` /
`vlm_analysis`) mit Filtern (Quelle, Typ, Identität) und Aktionen pro Zeile —
Event löschen oder ein unbekanntes Gesicht nachträglich einer Person zuordnen.
Es liest und schreibt direkt im `VisionStore`. Dieselben Daten werden dem LLM
über `vigilantia_query_events` zugänglich gemacht, sodass der Assistent Fragen wie
„Was war heute an der Tür?" oder „Wer war zuletzt da?" beantworten kann. Ein
**Bulk-Analyse-Button** stößt die Cluster-Beschreibung aller noch unbeschriebenen
Events an (mit Fortschritt + Abbrechen) — derselbe Lauf, den auch der Nacht-Job
fährt (siehe *Bulk-Beschreibung* unten).

Jede Zeile zeigt ein Vorschaubild (Gesichts-Crop oder verkleinertes Vollbild);
ein Klick öffnet das Vollbild groß, durch das man wie in einer Slideshow per
Pfeiltasten und Pfeil-Buttons blättert (links = älter, rechts = neuer). Ereignisse
eines abgeschlossenen Bursts haben kein Einzelbild mehr (es lebt im Film des
Vorkommnisses): ihre Zeile zeigt höchstens den Gesichts-Ausschnitt, und der
Film-Knopf spielt die Burst-Filme im Datei-Viewer ab (je Linse einer, bei mehreren
erst die Wahl). Ein Vorkommnis ohne Burst läuft dort als Bilderserie zum Durchblättern. Ein
Aktualisieren-Button lädt die Liste manuell neu — bewusst manuell statt
Auto-Refresh, damit Filtern/Taggen/Scrollen nicht gestört wird (der Live-Strom
läuft im Vigilantia-Feed).

Eine Live-**Vigilantia-Feed**-Karte auf der Hauptseite zeigt die letzten N
Events aller Quellen (mit Thumbnail).

## Bulk-Beschreibung (Cluster-Analyse)

Bewegungs- und Gesichts-Events tragen zunächst nur Metadaten (Zeitstempel,
`area_ratio`, erkannte Person) — die eigentliche Szenenbeschreibung steht im Feld
`classification.description` und entsteht erst durch einen VLM-Call. Die
Hintergrund-Überwachung lässt das VLM bewusst **aus** (GPU-schonend), sodass
diese Beschreibungen separat nachgezogen werden. `vigilantia_query_events` liefert
für unbeschriebene Events also nur „Bewegung um 14:03" und erkannte Gesichter,
keine Erzählung — bis die Beschreibung erzeugt wurde.

Damit das Nachziehen bezahlbar bleibt, werden Events vor dem VLM **geclustert**:
ein Call pro *Vorkommnis*, nicht pro Frame. Eine Person, die 40 s durchs Bild
läuft und 30 Motion-Events auslöst, wird einmal beschrieben. Das Clustering läuft
über Perceptual-Hash (pHash) plus ein Zeit-Bucket — visuell ähnliche Frames
innerhalb desselben Zeitfensters landen in einem Cluster, der Repräsentant
(ältestes Mitglied) wird beschrieben, und die Beschreibung wird idempotent auf
alle Mitglieder angewandt. Implementierung: `aifred/plugins/tools/vigilantia/vision_cluster.py`
(Clustering) + `aifred/plugins/tools/vigilantia/vision_bulk.py` (`run_bulk_describe` — die geteilte
Orchestrierung). Zwei Stellschrauben in `config.py`:

- `VISION_CLUSTER_BUCKET_SECONDS` (Standard `300`) — Zeitfenster, in dem ähnliche
  Frames zu einem Cluster zusammengefasst werden; danach beginnt ein neuer
  Cluster, auch bei weiter ähnlichen Frames (verhindert ewige Cluster bei
  „Person sitzt 8 h vor der Cam").
- `VISION_CLUSTER_PHASH_THRESHOLD` (Standard `5`) — Hamming-Distanz zweier
  64-bit-Hashes, unter der zwei Frames als „ähnlich" gelten.

**Der Algorithmus im Detail** (`cluster_events` in `vision_cluster.py`): Die
unbeschriebenen Events werden chronologisch durchlaufen, pro Quelle wird *ein
offener* Cluster gehalten. Für jedes Event:

1. Das gespeicherte Frame wird von der Platte gelesen und sein **64-bit
   Perceptual-Hash** berechnet. Fehlt die Datei oder lässt sich kein Hash bilden,
   bekommt das Event `cluster_id = ""` (Solo — wird einzeln beschrieben).
2. Liegt der Zeitstempel mehr als `BUCKET_SECONDS` nach dem Beginn des offenen
   Clusters, wird dieser geschlossen und ein neuer begonnen (der Zeit-Bucket-Cap
   — verhindert, dass ein Dauergeschehen alles in einen Cluster zieht).
3. Sonst wird der neue pHash gegen die Hashes der bisherigen Cluster-Mitglieder
   verglichen. Ist die **Hamming-Distanz zu *irgendeinem* Mitglied ≤
   `PHASH_THRESHOLD`**, gehört das Frame in diesen Cluster; andernfalls wird ein
   neuer Cluster aufgemacht.

Jeder Cluster bekommt eine **deterministische ID** der Form
`{kamera-slug}-{zeit-bucket}-{hash-präfix}` (der Bucket auf die
`BUCKET_SECONDS`-Grenze abgerundet). Deterministisch heißt: derselbe Frame landet
bei einem wiederholten Lauf in derselben Cluster-ID — Läufe sind also idempotent
und überschneidungsfrei. Die berechneten IDs schreibt `write_clusters` in die
`cluster_id`-Spalte jedes Events.

Beschrieben wird dann pro Cluster **nur der Repräsentant** (das erste, älteste
Mitglied) per VLM; `apply_cluster_description` verteilt den Text auf alle
Mitglieder mit derselben `cluster_id`. Solo-Events (leerer `cluster_id`) werden
einzeln beschrieben. `vigilantia_query_events` gruppiert beim Abruf erneut nach
`cluster_id` und liefert pro Cluster eine Zeile (`frames_in_cluster` = Zahl der
Mitglieder).

Drei Wege lösen denselben Lauf aus:

1. **Casus-Button** — manueller Bulk-Lauf über die UI, mit Fortschrittsbalken,
   Abbrechen; kann kein Bildbeschreiber der Liste beschreiben, hält der Lauf an und sagt es.
2. **Aufräumlauf** — die tägliche Garbage-Collection um `GARBAGE_COLLECTION_HOUR`
   (Standard `03:00`) beschreibt **erst** alle noch unerfassten Events, **dann**
   prunt sie. So hat jeder Frame eine Beschreibung, bevor er nach Ablauf der TTL
   gelöscht wird, und die Tageschronik ist morgens vollständig — auch ohne
   geöffnetes Vorschau-Popup. Zwei Teile, je ein Schalter im Einstellungsformular des Plugins
   (Einstellungen → Plugins → Zahnrad bei „Vigilantia“, auch bei abgeschaltetem Plugin erreichbar; dort auch die
   Aufbewahrung in Tagen; der einzige Weg, diese drei Werte zu ändern: nicht mehr auf der Seite Vigilantia;
   gespeichert als `face_recognition.gc_describe` „Nachts nachbeschreiben“, `face_recognition.gc_prune`
   „Alte Ereignisse nach Frist löschen“, beide Standard an, auch bei abgeschaltetem
   Plugin gelesen): das Nachbeschreiben gehört dem Plugin (läuft nur bei Vigilantia an
   und Schalter an), das Löschen nach `retention_days` läuft auch bei
   Vigilantia aus, damit Kamerabilder nicht über die Frist liegen bleiben: Das Plugin meldet den Lauf als
   Datenschutz-Teil (`background_parts()` → `vigilantia_gc`, `BackgroundPart(…, privacy=True)`). Code:
   `vision_gc_task` / `run_vision_gc` in `aifred/plugins/tools/vigilantia/vision_cleanup.py`.
3. **On-demand** — `vigilantia_query_events` mit `describe=true` zieht fehlende
   Beschreibungen nur für das gerade abgefragte Zeitfenster vorab. Das deckt
   frische Daten des laufenden Tages ab, die der Nutzer abfragt, bevor der
   Nacht-Lauf greift. Der Aufwand bleibt durch Zeitfenster + Clustering
   begrenzt.

## Modell-Lifecycle

Zwei Modelle stützen dieses Plugin, beide bei Bedarf geladen:

- **InsightFace `buffalo_l`** — Gesichtserkennung + Embedding. Beim ersten Aufruf
  automatisch nach `~/.insightface/models/buffalo_l/` heruntergeladen (~280 MB).
  Lazy Init, eine Instanz pro Prozess. Provider und GPU sind konfigurierbar; auf
  einem GPU-armen Host wird auf `CPUExecutionProvider` zurückgefallen.
- **VLM (das Vision-LLM der Agenten)** — Bildbeschreibung. Das Modell wird nur dort gewählt
  (Hauptseite → „Agenten und Modelle“ → Vision-LLM, gespeichert als `backend_models[<Backend>]["vision"]`);
  die Vigilantia-Einstellungen zeigen es an, das Plugin hat keine eigene Modellwahl. Die Reihenfolge der
  Beschreiber steht in den Einstellungen („Bildbeschreiber (Reihenfolge)“).
  Multi-Image-Inputs werden als zeitliche Sequenz
  gesendet. Das Modell bleibt per `keep_alive` (Standard `30m`) im VRAM; im
  `live`-Modus wird `keep_alive` auf `-1` gezwungen, sodass das Modell für
  Always-On-Überwachung dauerhaft geladen bleibt (beides Kern-Einstellung `image_model`, siehe unten).

Die GPU-Platzierung ist automatisch (`gpu_id: "auto"`). Der Chat-LLM besitzt die
schnellste Compute-Klasse; das VLM und InsightFace teilen sich den
*Side-Channel-Tier* (die Klasse darunter), mit einem weichen Floor von Compute
Capability ≥ 7.0 (Volta+), damit eine langsame Pascal-Karte nur als Notnagel
genutzt wird. Siehe `aifred/lib/vision_gpu_select.py`.

## Bildmodell (Kern-Einstellung)

Wie das Bildmodell bleibt, ist seit 5c-2b keine Einstellung des Plugins mehr, sondern des Kerns
(`image_model` in `data/settings.json`, `aifred/lib/image_model.py`; Oberfläche: Einstellungen → „Bildmodell“),
denn auch die Bildbeschreibung im Chat braucht es:

- **`mode`** — `on-demand` (Standard): das VLM lädt bei Bedarf und bleibt `keep_alive` (typisch 30 min);
  `live`: es bleibt dauerhaft geladen (`keep_alive=-1`) für Always-On-/Türsteher-Überwachung, lädt beim
  Umschalten und beim Serverstart, solange sein Platz freigehalten wird, und wird entladen, sobald das nicht mehr gilt
  (Reserve aus, zurück auf on-demand, das letzte Plugin mit Bedarf abgeschaltet; `image_model.follow_live`).
- **`reserve`** — Platz auf den Karten freihalten, auch ohne Plugin, das ihn braucht.
- **`host`**, **`keep_alive`**, **`num_ctx`** — der Ollama-Seitenkanal (nur in der Datei).

Das Plugin meldet `needs_image_model` (solange es an ist): Ein Werkzeug kann mitten in einer Antwort eine Kamera
ansehen, also hält der Kern den Platz des Bildmodells frei (`image_model.space_held`), unabhängig davon, ob das Auge
scharf ist. Beim Umzug zieht `scripts/migrate_image_model_to_core.py` die alten Schlüssel `vision_mode` und `vlm`
einmalig aus der `settings.json` des Plugins in den Kern.

## Konfiguration

Alle Einstellungen liegen in `aifred/plugins/tools/vigilantia/settings.json` und
werden bei jedem Call frisch geladen, sodass man sie aus dem Plugin-Manager ohne
Neustart anpassen kann. Wichtige Gruppen:

- **`face_recognition`** — `providers`, `gpu_id` (int / `"auto"` / `null` für
  Nur-CPU), `det_size`, `model_name` (`buffalo_l`), `threshold_known`,
  `threshold_unsure`, `retention_days`, `gc_describe` und `gc_prune` (die zwei
  Schalter des Aufräumlaufs, Standard an; alle drei werden im Plugin-Formular geändert, nicht auf der Seite Vigilantia).
- **`watch`** — `default_fps`, die Motion-Schwellwerte (`motion_min_area_ratio`,
  `motion_history_frames`, `motion_var_threshold`, `motion_warmup_frames`),
  `min_event_interval_sec`, `save_event_frames`, `run_face_detect_on_motion`,
  `burst_interval_sec`, `burst_linger_sec`, `preroll_sec`.
- **`snapshot`** — `jpeg_quality`, `save_to_disk`, `retention_days`.
- **`events`** — Retention pro Typ (`retention_days_motion` / `_face` / `_vlm`)
  und `default_query_limit`.
- **`rtsp_cameras`** — Liste der RTSP-/IP-Kameras (`name`, `host`, `port`,
  `path`, `cred`, optional `ptz` / `onvif_port`). Zugangsdaten **nicht** hier,
  sondern via CredentialBroker (`.env`).
- **`zone_masks`** — pro Quelle die gemalte Zonen-Maske (`cols`, `rows`,
  `cells` als Ziffern 0–3, `enabled`); wird über den Zonen-Editor geschrieben.

Ollama muss erreichbar sein (Standard `http://localhost:11434`) und das
konfigurierte VLM muss gepullt sein. InsightFace braucht installiertes
`insightface` + `onnxruntime` (GPU oder CPU).

## Daten

Alles, was Vigilantia speichert, liegt unter `data/vigilantia/` (`config.VIGILANTIA_DIR`):

| Ort | Inhalt |
|---|---|
| `vigilantia.db` | Kameras, Ereignisse, Personen mit ihren Gesichts-Embeddings (`config.VIGILANTIA_DB_PATH`) |
| `faces/` | Gesichtsausschnitte: `enroll/face_<id>/` dauerhaft, `<Kamera>/<Datum>/` nach Frist gelöscht; unter `/_upload/face_crops/` |
| `preview.json` | Einstellungen der Live-Ansicht (`config.VIGILANTIA_PREVIEW_FILE`) |
| `toolcall/`, `motion/`, `photos/`, `films/`, `recordings/` | Bilder und Filme der Kameras, jeder Ordner einzeln unter `/_upload/vigilantia/<Ordner>/` |
| `models/` | Gewichte des Personen-Detektors (`VISION_MODELS_DIR`) |

Ausgeliefert werden nur die Bild- und Film-Ordner (`upload_folders` des Plugins); die Datenbank, `preview.json` und
`models/` sind nie unter `/_upload/` erreichbar und nie Anhang eines Kanals.

### Umzug vom alten Namen `vision` (Paket 5c-3, einmalig)

Bis 01.12.2026 hieß das Plugin `vision`; seine Datenbank lag in `data/vision/vision.db`, die Gesichter in
`data/vision/faces/`, die Einstellungen der Live-Ansicht in `data/vision_preview.json`, seine Einstellungen in
`aifred/plugins/tools/vision/settings.json`. `scripts/migrate_vision_to_vigilantia.py` zieht alles einmalig um, auch
die Regeln in `data/alert_rules.json` (Erzeuger `vigilantia`). Auf dem Mini, in dieser Reihenfolge:

1. Dienst stoppen (`systemctl stop aifred-intelligence.service`), **vor** dem Aktualisieren des Codes: Die Unit hat
   `Restart=always`, und der laufende Prozess lädt Module nach, die es dann nicht mehr gibt.
2. Code aktualisieren (merge).
3. `venv/bin/python scripts/migrate_vision_to_vigilantia.py --dry-run`: zeigt Pfade, Dateizahlen, Größen und was den
   Lauf aufhalten würde.
4. Ohne `--dry-run` laufen lassen.
5. Dienst starten.

Das Skript hält vor jedem Schreiben an, wenn der Dienst läuft oder ein Prozess die Datenbank offen hält (mit PID), wenn
ein Ziel schon existiert oder `data/alert_rules.json` schon Regeln von `vigilantia` hat. Lief der neue Code schon einmal
vor dem Skript, hat er am Start eine leere `vigilantia.db` bzw. einen leeren `faces/`-Ordner angelegt: Das Skript nennt
diesen Fall und die Pfade, die nach Prüfung von Hand weg müssen; es löscht selbst nichts.

Vor dem Verschieben legt es eine vollständige Kopie unter `data/vision.bak-<Datum>-<Zeit>/` an (`data/…` wie unter
`data/`, `plugin/…` die Dateien des Plugin-Ordners), vergleicht sie (SHA-256 je Datei, Zeilen je Tabelle) und vergleicht
nach dem Verschieben noch einmal. Ein zweiter Lauf nach einem, der mittendrin stehen blieb, vergleicht zuerst, was der
erste schon verschoben hat, mit dessen Kopie.

**Die Sicherung danach löschen:** Sie enthält die ganze Gesichtsdatenbank und entgeht der Aufbewahrungsfrist und dem
Löschen von Personen. Sobald das Ergebnis geprüft ist (Personen, Ereignisse und Kameras auf der Seite Vigilantia),
`data/vision.bak-*` löschen.

**Wiederherstellen** (solange die Sicherung da ist): Dienst stoppen, die neuen Orte beiseitelegen
(`data/vigilantia/vigilantia.db` samt `-wal`/`-shm`, `data/vigilantia/faces/`, `data/vigilantia/preview.json`,
`settings.json` und `.disabled` in `aifred/plugins/tools/vigilantia/`), den Inhalt von `<Sicherung>/data/` nach `data/`
kopieren (`cp -a <Sicherung>/data/. data/`, das bringt auch die alte `alert_rules.json` zurück) und
`<Sicherung>/plugin/*` nach `aifred/plugins/tools/vision/`; dann das Skript wieder laufen lassen.

## Anwendungsbeispiele

- „Mach ein Foto von der Haustür." → `vigilantia_capture`
- „Was siehst du gerade auf der Webcam?" → `vigilantia_analyze`
- „Merk dir diese Person als Alex." → `vigilantia_enroll_face` (für mehr Winkel
  wiederholen)
- „Überwache den Eingang und sag mir Bescheid, wenn jemand auftaucht." →
  `vigilantia_start_watch`
- „Wer war heute an der Tür?" → `vigilantia_query_events`
