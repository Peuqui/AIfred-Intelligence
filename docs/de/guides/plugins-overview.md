# Plugin-Übersicht

> **English version:** [plugins-overview.md](../../en/guides/plugins-overview.md)

AIfred verwendet ein einheitliches Plugin-System. Plugins werden automatisch erkannt — eine `.py`-Datei in `plugins/tools/` oder `plugins/channels/` ablegen, fertig.

> **Entwickler-Guide:** [Plugin Development Guide (EN)](../../en/guides/plugin-development.md)
> **Security:** [Security-Architektur](../architecture/security.md)

---

## Tool Plugins

Tool Plugins stellen dem LLM Werkzeuge zur Verfügung, die es autonom aufrufen kann.

### Scriptorium (Workspace: Dateien & Dokumente)

**Datei:** `plugins/tools/workspace/`

Dateizugriff auf das Dokumenten-Verzeichnis (`data/documents/`) und die Suche über alle indexierten Abschnitte, nach Bedeutung und Wortlaut.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `list_files` | Dateien im Dokumenten-Ordner auflisten | READONLY |
| `read_file` | Datei lesen (PDFs seitenweise mit `pages="1-5"`) | READONLY |
| `write_file` | Textdatei schreiben/bearbeiten (mit Verify) | WRITE_DATA |
| `create_folder` | Unterordner anlegen | WRITE_DATA |
| `copy_file` | Datei kopieren (serverseitig, binärsicher) | WRITE_DATA |
| `move_file` | Datei/Ordner verschieben (Index folgt) | WRITE_DATA |
| `delete_file` | Datei löschen (entfernt sie auch aus dem Index) | WRITE_DATA |
| `delete_folder` | Leeren Ordner löschen | WRITE_DATA |
| `index_document` | Datei in ChromaDB-Vektordatenbank einspeisen | WRITE_DATA |
| `search_documents` | Indexierte Dokumente nach Bedeutung und Wortlaut durchsuchen | READONLY |
| `list_indexed` | Alle indexierten Dokumente anzeigen | READONLY |
| `chromadb_stats` | Alle ChromaDB-Collections mit Eintragsanzahl anzeigen | READONLY |
| `chromadb_clear` | Alle Einträge einer Collection löschen | WRITE_SYSTEM |

**Features:**
- PDF-Lesen seitenweise (`pages="3,7,10-12"`)
- Textdateien abschnittweise lesen (`line_start`/`line_end` für große Dateien)
- Path-Traversal-Schutz (nur `data/documents/`)
- Write-Verify: Geschriebene Dateien werden nach Schreiben zurückgelesen und verglichen
- Schreiben nur für Textformate (.txt, .md, .csv, .json, .xml, .html)
- Zentrale ChromaDB-Verwaltung (Documents, Agent Memories)

> **Details:** [Workspace Plugin](plugins/workspace.md)

---

### EPIM (Persönliche Datenbank)

**Datei:** `plugins/tools/epim/`

Zugriff auf eine [EssentialPIM](https://www.essentialpim.com/)-Datenbank (Firebird 2.5, eingebettet) — Termine, Kontakte, Notizen, Aufgaben, Passwort-Titel. Jedes Modul einzeln aus, lesbar oder beschreibbar; ohne beschreibbares Modul ist die Datei schreibgeschützt.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `epim_search` | Einträge suchen, Listen (Kategorien, Kalender, Aufgabenlisten, Notizbäume) | READONLY |
| `epim_get` | Einen Eintrag mit allen Details lesen | READONLY |
| `epim_create` | Neuen Eintrag anlegen | WRITE_DATA |
| `epim_update` | Eintrag ändern/verschieben | WRITE_DATA |
| `epim_delete` | In den EPIM-Papierkorb verschieben | WRITE_SYSTEM |

**Features:**
- Kurze Transaktionen, Schreibschutz durch die Engine, Neuverbindung nach Spiegeltausch
- Strikte Argumente und strikter Feld-Codec (verweigert statt Daten zu verlieren)
- Wartungs-CLI (Prüfen, Neuaufbau, Spiegel von einem Windows-Rechner)

> **Details:** [EPIM Plugin](plugins/epim.md)

---

### Nextcloud (Kalender, Aufgaben, Kontakte)

**Datei:** `plugins/tools/nextcloud/`

Termine, Aufgaben und Kontakte aus Nextcloud über CalDAV und CardDAV. Jedes Modul einzeln aus, lesbar oder beschreibbar; geschrieben wird nur, wo Nextcloud dem eingetragenen Benutzer das Schreibrecht gibt. Unabhängig vom EPIM-Plugin.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `nextcloud_search` | Termine im Zeitraum, Aufgaben, Kontakte, Notizen; Kalender, Aufgabenlisten, Adressbücher | WRITE_DATA |
| `nextcloud_get` | Einen Eintrag mit allen Details lesen | WRITE_DATA |
| `nextcloud_create` | Termin, Aufgabe, Kontakt oder Notiz anlegen | WRITE_DATA |
| `nextcloud_update` | Termin, Aufgabe, Kontakt oder Notiz ändern | WRITE_DATA |
| `nextcloud_delete` | Termin, Aufgabe, Kontakt oder Notiz löschen | WRITE_SYSTEM |
| `nextcloud_file_list`, `_read` | Dateien im Agentenordner auflisten, suchen, lesen | WRITE_DATA |
| `nextcloud_file_write`, `_move` | Dateien im Agentenordner schreiben, verschieben | WRITE_DATA |
| `nextcloud_file_delete` | Datei in den Papierkorb legen | WRITE_SYSTEM |

> **Details:** [Nextcloud Plugin](plugins/nextcloud.md)

---

### Investigatio (Web-Recherche)

**Datei:** `plugins/tools/research/`

Automatische Web-Recherche mit mehreren Such-APIs — jede Recherche läuft frisch.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `web_search` | Web-Suche über Brave, Tavily oder SearXNG | READONLY |
| `web_fetch` | URL-Inhalt abrufen und extrahieren | READONLY |

**Features:**
- Multi-API mit automatischem Fallback
- Scraping und Ranking der Ergebnisse

> **Details:** [Research Plugin](plugins/research.md)

---

### Laboratorium (Sandbox: Code-Ausführung)

**Datei:** `plugins/tools/sandbox/`

Isolierte Python-Code-Ausführung in Subprocess.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `execute_code` | Python-Code ausführen (Dokumente read-only) | WRITE_DATA |
| `execute_code_write` | Python-Code ausführen mit Schreibzugriff auf Dokumente | WRITE_DATA |
| `render_html` | Von der Sandbox erzeugte HTML-Seite im Headless-Browser rendern und prüfen | WRITE_DATA |

**Features:**
- Isolierter Subprocess
- Unterstützt interaktive HTML/JS-Visualisierungen
- Timeout-Schutz
- Bibliotheksliste aus `sandbox_libraries.json`, begrenzte Rechen-Threads (OpenCV importierbar)

> **Details:** [Sandbox Plugin](plugins/sandbox.md)

---

### Sub-Agentes (Sub-Agenten)

**Datei:** `plugins/tools/subagent/`

Hauptagenten delegieren abgegrenzte Aufgaben an Sub-Agenten: frischer Modellaufruf mit eigenem Kontext und Werkzeugkasten, nur der Bericht geht als Werkzeug-Ergebnis zurück, das vollständige Transkript erscheint aufklappbar in der Chat-Bubble. Einstellungen über das Zahnrad: erlaubte Tiers (Vorgabe 0+2), Rekursionstiefe (Vorgabe 1), Sub-Agent als anderer Hauptagent (Vorgabe aus). Mit der dritten Einstellung verteilt sich die Arbeit auf mehrere Hauptagenten: Ein schlanker Hauptagent delegiert Spezialarbeit an Agenten mit passender Fachrolle (Identity und Personality) und passenden Werkzeugen und spart so bis zu rund 45 % Prefill je Turn (Messung im Plugin-Guide). Ergebnisse des Sub-Agenten (Sandbox-Seiten mit Quelltext, Screenshots, Kamerabilder, Quellen) erscheinen zugeklappt in der Bubble.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `delegate_task` | Teilaufgabe mit vollständiger Übergabe an einen Sub-Agenten geben; Ergebnis ist dessen Bericht | READONLY |
| `run_task_plan` | Großen Auftrag als Plan aus mehreren Teilen ausführen (Rahmen, Teile mit Positionen, optional Spalten), je Teil ein Sub-Agent mit Zeitlimit; Ergebnis sind die Zählzeile „N von M Positionen geprüft“ und alle Einträge. Steht nur in der Whitelist von AIfred | READONLY |

> **Details:** [Sub-Agenten Plugin](plugins/subagent.md), Architektur: [Sub-Agenten als Plugin](../architecture/subagent-plugin.md)

---

### Calculator

**Datei:** `plugins/tools/calculator/`

Mathematische Berechnungen.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `calculate` | Mathematische Ausdrücke berechnen | READONLY |

> **Details:** [Calculator Plugin](plugins/calculator.md)

---

### Auditorium (Audio-Player)

**Datei:** `plugins/tools/audio_player/`

Audio-Wiedergabe auf dem Server.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `audio_play` | Audio-Datei abspielen (WAV, MP3, OGG, FLAC) | READONLY |
| `audio_stop` | Wiedergabe stoppen | READONLY |
| `audio_status` | Wiedergabe-Status abfragen | READONLY |

> **Details:** [Audio Player Plugin](plugins/audio-player.md)

---

### Horarium

**Datei:** `plugins/tools/horarium/`

Geplante Aufgaben für AIfred.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `horarium_create` | Zeitgesteuerten Job anlegen | WRITE_DATA |
| `horarium_list` | Alle geplanten Jobs auflisten | READONLY |
| `horarium_update` | Job ändern | WRITE_DATA |
| `horarium_delete` | Job löschen | WRITE_DATA |

**Features:**
- Drei Schedule-Typen: `cron`, `interval` (Sekunden), `once` (ISO-Timestamp)
- Delivery-Modi: `review`, `announce`, `webhook`
- Isolierte Sessions pro Job
- Teilaufträge: ein Job kann einen Plan tragen (Rahmen, Teile mit Positionen, Spalten); `horarium_update` ändert einzelne Teile (`part_add`, `part_update`, `part_remove`)

> **Details:** [Horarium Plugin](plugins/horarium.md)

---

### System Monitor

**Datei:** `plugins/tools/system_monitor/`

Hardware-Status: CPU, RAM, GPU, Festplatte, Temperatur.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `system_status` | Hardware-Status abfragen (CPU, RAM, GPU, Disk, Temperatur) | READONLY |

> **Details:** [System Monitor Plugin](plugins/system-monitor.md)

---

### Google Suite

**Verzeichnis:** `plugins/tools/google_suite/`

OAuth 2.0 Integration für Google Calendar, Contacts, Tasks und Drive. Orchestrator-Plugin; jeder Dienst einzeln aus, nur lesend oder lesend und schreibend. Die Tools für Tasks und Drive stehen im [Plugin-Guide](plugins/google-suite.md).

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `google_calendar_list_events` | Termine in einem Zeitraum abrufen | READONLY |
| `google_calendar_create_event` | Neuen Termin erstellen | WRITE_DATA |
| `google_calendar_update_event` | Bestehenden Termin ändern | WRITE_DATA |
| `google_calendar_delete_event` | Termin löschen | WRITE_DATA |
| `google_calendar_list_calendars` | Alle Kalender auflisten | READONLY |
| `google_contacts_list_all` | Alle Kontakte abrufen (paginiert) | READONLY |
| `google_contacts_list_groups` | Kontaktgruppen/Labels auflisten | READONLY |
| `google_contacts_list_by_group` | Kontakte einer Gruppe abrufen | READONLY |
| `google_contacts_search` | Kontakte nach Name/E-Mail suchen | READONLY |
| `google_contacts_create` | Neuen Kontakt anlegen | WRITE_DATA |
| `google_contacts_update` | Kontakt aktualisieren | WRITE_DATA |
| `google_contacts_delete` | Kontakt löschen | WRITE_DATA |

**Features:**
- Ein OAuth-Login für alle Dienste (Scopes werden aggregiert)
- Je Dienst Aus / Lesen / Lesen und Schreiben (Standard: alle vier „Lesen“); die Stufe setzt AIfred selbst durch, ein Wechsel braucht kein Neuverbinden
- Drive: Agenten arbeiten nur im Agenten-Ordner (`GOOGLE_DRIVE_AGENT_FOLDER`); die Dokumentenseite zeigt das ganze Drive (durchsuchbar, Vorschau, Download inkl. Export, Upload)
- Gruppen-Support: Kontakte kategorisieren, nach Gruppe filtern
- Fernet-verschlüsselte Token-Speicherung

**Voraussetzung:** Google Cloud Console Setup + OAuth-Flow. Siehe [OAuth Broker](plugins/oauth.md).

> **Details:** [Google Suite Plugin](plugins/google-suite.md)

---

### Translator (DeepL)

**Datei:** `plugins/tools/translator/`

Textübersetzung via DeepL API mit automatischer Quellsprach-Erkennung. 30+ Sprachen, 500.000 Zeichen/Monat kostenlos.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `translate` | Text in eine Zielsprache übersetzen | READONLY |

> **Details:** [Translator Plugin](plugins/translator.md)

---

### Narrator (Dokument → Audio)

**Datei:** `plugins/tools/narrator/`

Vertont ganze Textdokumente aus dem Workspace zu einer MP3-Datei — serverseitig gechunkt und synthetisiert, der Text passiert nie den LLM-Kontext. Die Engine kommt aus AIfreds Liste in der TTS-Suite, die Stimme (pro Engine) ist über das Zahnrad im Plugin-Tab einstellbar.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `narrate_file` | Textdatei zu einer MP3-Audiodatei vertonen | WRITE_DATA |
| `list_narrator_voices` | Stimmen der effektiven Engine auflisten | READONLY |

> **Details:** [Narrator Plugin](plugins/narrator.md)

---

### Typographus (Drucker, CUPS)

**Datei:** `plugins/tools/printer/`

Druckt Dateien aus dem Dokumentenbereich über CUPS und meldet Druckerzustand, Warnungen und Füllstände. Die Drucker kommen aus CUPS, keiner ist im Plugin fest eingetragen.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `print_file` | Datei aus dem Dokumentenbereich drucken (Kopien, Seiten, beidseitig) | COMMUNICATE |
| `printer_status` | Zustand, Warnungen, Auftragsschlange und Füllstände | READONLY |

> **Details:** [Drucker Plugin](plugins/printer.md)

---

### Vigilantia (Kamera + VLM)

**Datei:** `plugins/tools/vigilantia/`

Werkzeuge des Kamera-Plugins Vigilantia — Bild-Snapshots, VLM-Analyse, Gesichtserkennung und Watcher-Steuerung. Aufbauend auf der FrameHub-Pipeline und der Personarium-Identitäten-Datenbank.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `vigilantia_list_sources` | Verfügbare Kameraquellen mit Status auflisten | READONLY |
| `vigilantia_rescan_sources` | Source-Discovery neu starten (z.B. nach Hardware-Wechsel) | READONLY |
| `vigilantia_capture` | Foto oder Film einer Quelle aufnehmen | READONLY |
| `vigilantia_analyze` | VLM-Analyse eines Kamerabilds oder -films (Bilder des Chats: Kern-Werkzeug `describe_image`) | READONLY |
| `vigilantia_enroll_face` | Gesicht zur Personarium-Datenbank hinzufügen (Identitäts-Enrollment) | WRITE_DATA |
| `vigilantia_start_watch` | Background-Watcher (Motion + Face + optional VLM) auf einer Quelle starten | WRITE_DATA |
| `vigilantia_stop_watch` | Background-Watcher auf einer Quelle stoppen | WRITE_DATA |
| `vigilantia_list_active_watches` | Aktive Watcher auflisten | READONLY |
| `vigilantia_query_events` | Vergangene Kamera-Ereignisse durchsuchen (Filter: Typ, Quelle, Face-ID, Zeitraum) | READONLY |

> **Details:** [Plugin Vigilantia](plugins/vigilantia.md)

---

### Biblia (Bibel)

**Datei:** `plugins/tools/bible/`

Bibel-Zugriff über ein Tool: exakter Stellen-Lookup für benannte Referenzen und thematische Vektorsuche, Modus automatisch aus der Anfrage gewählt.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `search_bible` | Bibelstelle nachschlagen oder thematisch suchen (Modus automatisch) | READONLY |

> **Details:** [Bible Plugin](plugins/bible.md)

---

### Judaica

**Datei:** `plugins/tools/judaica/`

Zugriff auf den jüdischen Quellkorpus (Tanach, Talmud, Mischna, Midrasch, Halacha, klassische Tora-Kommentare) per exaktem Stellen-Lookup oder thematischer Vektorsuche.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `search_judaica` | Quelle nachschlagen oder thematisch suchen (Modus automatisch) | READONLY |

> **Details:** [Judaica Plugin](plugins/judaica.md)

---

## Channel Plugins

Channel Plugins verbinden AIfred mit externen Kommunikationskanälen. Eingehende Nachrichten werden automatisch verarbeitet und optional beantwortet.

> **Sprachsteuerung:** Die Sprachbedienung läuft über „FreeEcho.2“ — Custom-Firmware für den Amazon Echo Dot 2, die das Gerät vom Cloud-Zwang befreit und als lokales Sprach-Interface nutzbar macht. Die Geräte-Firmware lebt in einem separaten Projekt, aber die AIfred-seitige Integration ist ein vollwertiges Channel-Plugin in diesem Repository (`plugins/channels/freeecho2_channel/`, siehe unten).

**Outbound Markdown:** Agenten antworten in Markdown. Jeder Channel wandelt das via `BaseChannel.format_outbound()` in ein Format, das der Empfänger darstellen kann: Email bekommt HTML mit Plaintext-Fallback (multipart/alternative), Telegram bekommt gestripptes Plain, Discord bleibt Markdown (rendert es nativ). Gemeinsame Konverter liegen in `aifred/lib/markdown_render.py` (`md_to_html`, `md_to_plain`). Vollständiges Pattern für neue Channels siehe [Plugin Development → Outbound Markdown Conversion](../../en/guides/plugin-development.md#outbound-markdown-conversion) (englisch).

### Email

**Datei:** `plugins/channels/email_channel/`

IMAP IDLE Push-basierter E-Mail-Monitor mit SMTP Auto-Reply.

**Features:**
- IMAP IDLE (Push, kein Polling)
- Ordner-Management (verschieben, erstellen, auflisten)
- Markieren (gelesen/ungelesen/markiert)
- Auto-Reply pro Kanal konfigurierbar
- Optional ein zweites Postfach, das Agenten über `email_readonly` nur lesen (Tier WRITE_DATA)

> **Details:** [Email Plugin](plugins/email.md)

---

### Discord

**Datei:** `plugins/channels/discord_channel/`

Discord Bot mit Channel- und DM-Support.

**Features:**
- WebSocket/Gateway-Verbindung
- Absender-Allowlist (Pflicht — siehe unten)
- `/clear` Slash Command (setzt die Konversation zurück UND löscht Channel-Nachrichten, soweit die Berechtigungen es erlauben)
- Kanal- und DM-Nachrichten

**Allowlist (Pflicht):** Der Bot antwortet nur User-IDs, die in den Plugin-Settings gelistet sind (Zahnrad → *Allowed user IDs*, kommagetrennt). Leere Liste heißt **niemand**; das `*`-Wildcard wird **nicht** unterstützt — ein weltoffener Bot ließe jeden dein LLM steuern. **Onboarding eines neuen Users:** einmal den Bot anschreiben lassen — der Versuch wird abgelehnt, aber die numerische User-ID erscheint im Log (`blocked message from user <ID>`); diese ID ins Allowlist-Feld eintragen.

> **Details:** [Discord Plugin](plugins/discord.md)

---

### Telegram

**Datei:** `plugins/channels/telegram_channel/`

Telegram Bot via Long Polling.

**Features:**
- Absender-Allowlist (Pflicht — siehe unten)
- `/clear` löscht die Konversation: Kontext-Reset + Bulk-Delete aller getrackten Chat-Nachrichten (Telegram-Limits gelten: nur Nachrichten, die der Bot gesehen/gesendet hat, jünger als 48 h)
- Nachrichten, die während AIfred-Downtime eingingen, werden beim Start nachgeholt (Telegram puffert bis zu 24 h)
- Antwortet immer auf angenommene Nachrichten (kein Auto-Reply-Schalter)
- Setup-Guide: [Telegram Setup](telegram-setup.md)

**Allowlist (Pflicht):** Gleiches Modell wie Discord — der Bot antwortet nur User-IDs aus den Plugin-Settings (Zahnrad → *Allowed user IDs*). Leer = niemand, `*` wird **nicht** unterstützt. **Onboarding eines neuen Users:** einmal den Bot anschreiben lassen; die numerische User-ID erscheint im Log (`blocked message from <ID>`) — ins Allowlist-Feld eintragen.

> **Details:** [Telegram Plugin](plugins/telegram.md)

---

### FreeEcho.2 (Voice)

**Datei:** `plugins/channels/freeecho2_channel/`

Voice-Channel für das FreeEcho.2-Gerät (siehe Sprachsteuerungs-Hinweis oben). Eingehende Transkripte werden wie bei jedem anderen Channel beantwortet; Antworten werden über die plugin-eigene TTS-Engine als Audio synthetisiert.

**Features:**
- Eigene TTS-Engine, pro Plugin konfiguriert (unabhängig vom Browser)
- Always-Reply-Channel (Sprach-Terminal)
- i18n + agentenspezifische Prompts

**Auth-Token (empfohlen):** Das Plugin betreibt einen WebSocket-Server, mit dem sich das Gerät verbindet. Setze ein Shared Secret in den Channel-Settings (Zahnrad → *Auth token*) **und** denselben Wert in der Web-UI des Pucks (Server → *Auth token*): Registrierungen ohne passendes Token werden abgelehnt, bevor sie einen Device-Slot belegen oder die STT→LLM→TTS-Pipeline steuern können. Ohne Token akzeptiert der Server jeden Host, der den Port erreicht (beim Start wird eine Warnung geloggt). Der explizite *Authentication*-Schalter neben dem Token-Feld kann die Prüfung deaktivieren; nur das wörtliche „Off“ tut das — fail-safe Richtung an.

---

### Vigilantia (Kamera-Überwachung)

**Code:** im Ordner des Plugins `aifred/plugins/tools/vigilantia/` (`frame_hub.py`, `vision_watcher.py`, `frame_sources/`, `vision_*.py`, seit Paket 5c-4); die Seiten der Oberfläche (`Vision*.vue`) liegen noch in `frontend/src/` und folgen in einem späteren Schritt

Kontinuierliche Kamera-Überwachung — Master Eye, Background-Watcher, Casus Event-Browser, Personarium-Identitäten-Datenbank. Baut auf der FrameHub-Pipeline auf (Frame-Quellen: RTSP + V4L2 in `aifred/plugins/tools/vigilantia/frame_sources/`); die LLM-seitigen Werkzeuge stehen unter [Vigilantia (Kamera + VLM)](#vigilantia-kamera--vlm).

**Features:**
- **Master Eye + Per-Source Watcher** im Message-Hub-Worker-Prozess (überlebt Browser-Disconnects)
- **Motion-Detection** via OpenCV MOG2 mit konfigurierbarer Min-Area-Ratio, Warmup-Frames, Event-Throttling
- **Gesichtserkennung** mit insightface (`buffalo_l`), wählbarem Execution-Provider (CUDA/CPU/CoreML), Continuous-Detection-Modus
- **Personarium**: Identitäten-Datenbank für Enrollment (Name + ID + Gruppe), Multi-Pose-Wizard, Known/Unsure/Unknown-Klassifikation via Cosine-Similarity
- **Casus Event-Browser**: Filter (Typ, Quelle, Face-ID), Pagination, Single-Event VLM-Analyse, Bulk-Mode mit Progress + Cancel
- **pHash-Dedup + Cluster-Modus**: Perceptual-Hash auf jedem Event-Frame, Near-Duplicates werden zu Clustern zusammengefasst
- **Beschreiber-Liste** auch für die Bulk-VLM-Analyse — jedes Vorkommnis fragt die Liste, kann keiner beschreiben, hält der Lauf an
- **Vigilantia-Feed Live-Card** auf der Hauptseite zeigt die letzten N Events aller Quellen

Die LLM-seitigen Werkzeuge (capture, analyze, enroll_face, start_watch usw.) stehen unter [Vigilantia (Kamera + VLM)](#vigilantia-kamera--vlm); die Überwachung ist die dauerhafte Schicht darüber.

---

## Plugin-Architektur

```
aifred/plugins/
├── tools/                  # Tool Plugins (LLM-Werkzeuge)
│   ├── workspace/          # Dateien & ChromaDB
│   ├── research/           # Web-Recherche
│   ├── sandbox/            # Code-Ausführung
│   ├── calculator/         # Mathematik
│   ├── audio_player/       # Audio-Wiedergabe
│   ├── horarium/     # Geplante Aufgaben
│   ├── translator/         # DeepL-Übersetzung
│   ├── narrator/           # Dokument → MP3 (narrate_file)
│   ├── printer/            # Drucken + Druckerstatus (CUPS)
│   ├── vigilantia/         # Kamera-Snapshots, VLM, Gesichtserkennung
│   ├── bible/              # Bibel-Lookup + thematische Suche
│   ├── judaica/            # Jüdischer Quellkorpus
│   ├── epim/               # EPIM-Datenbank
│   │   ├── tools.py
│   │   └── db.py
│   └── google_suite/       # Google Calendar + Contacts (OAuth)
│       ├── calendar/
│       └── contacts/
└── channels/               # Channel Plugins (Kommunikation)
    ├── email_channel/      # E-Mail (IMAP/SMTP)
    ├── discord_channel/    # Discord Bot
    ├── telegram_channel/   # Telegram Bot
    └── freeecho2_channel/  # FreeEcho.2 Sprach-Terminal
```

**Auto-Discovery:** Jede `.py`-Datei mit einem `plugin`-Attribut (Tool) oder einer `BaseChannel`-Subklasse (Channel) wird automatisch erkannt. Kein Registrieren nötig.

**Security Tiers:**

| Tier | Stufe | Beispiele |
|------|-------|-----------|
| 0 | READONLY | Suchen, Lesen, Auflisten |
| 1 | COMMUNICATE | E-Mail senden, Discord-Nachricht |
| 2 | WRITE_DATA | Erstellen, Ändern, Code ausführen |
| 3 | WRITE_SYSTEM | Löschen, System-Operationen |
| 4 | ADMIN | Shell-Zugriff (nicht implementiert) |

**Plugin Manager:** Plugins können zur Laufzeit über das UI-Modal aktiviert/deaktiviert werden (legt die Markierung `.disabled` in den Ordner des Plugins, der Code bleibt liegen).
