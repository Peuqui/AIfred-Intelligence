# Plugin-Übersicht

> **English version:** [plugins-overview.md](../../en/guides/plugins-overview.md)

AIfred verwendet ein einheitliches Plugin-System. Plugins werden automatisch erkannt — ein Ordner mit `__init__.py` (ein Python-Paket) in `plugins/tools/` oder `plugins/channels/`, fertig.

> **Entwickler-Guide:** [Plugin Development Guide (EN)](../../en/guides/plugin-development.md)
> **Security:** [Security-Architektur](../architecture/security.md)

---

## Tool Plugins

Tool Plugins stellen dem LLM Werkzeuge zur Verfügung, die es autonom aufrufen kann.

Die Dateiwerkzeuge des Dokumentenordners (`list_files`, `read_file`, `write_file`, `search_documents`, `index_document` …)
sind kein Plugin mehr, sondern Kern (seit 01.12.2026, früher das Plugin „Scriptorium“): siehe
[Dateiwerkzeuge des Dokumentenordners](document-tools.md).

Die geplanten Aufgaben (`horarium_create`, `horarium_list`, `horarium_update`, `horarium_delete`) sind ebenfalls kein Plugin
mehr, sondern Kern (seit 01.12.2026, früher das Tool-Plugin „Horarium“): siehe [Horarium](horarium.md).

---

### EPIM (Persönliche Datenbank)

**Datei:** `plugins/tools/epim/`

Zugriff auf eine [EssentialPIM](https://www.essentialpim.com/)-Datenbank (Firebird 2.5, eingebettet) — Termine, Kontakte, Notizen, Aufgaben, Passwort-Titel. Jedes Modul einzeln aus, lesbar oder beschreibbar; ohne beschreibbares Modul ist die Datei schreibgeschützt.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `epim_search` | Einträge suchen, Listen (Kategorien, Kalender, Aufgabenlisten, Notizbäume) | WRITE_DATA |
| `epim_get` | Einen Eintrag mit allen Details lesen | WRITE_DATA |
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

Termine, Aufgaben, Kontakte und Notizen aus Nextcloud über CalDAV und CardDAV, dazu Dateien im Agentenordner über WebDAV. Jedes Modul einzeln aus, lesbar oder beschreibbar; geschrieben wird nur, wo Nextcloud dem eingetragenen Benutzer das Schreibrecht gibt. Unabhängig vom EPIM-Plugin.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `nextcloud_search` | Termine im Zeitraum, Aufgaben, Kontakte, Notizen; Kalender, Aufgabenlisten, Adressbücher | WRITE_DATA |
| `nextcloud_get` | Einen Eintrag mit allen Details lesen | WRITE_DATA |
| `nextcloud_create` | Termin, Aufgabe, Kontakt oder Notiz anlegen | WRITE_DATA |
| `nextcloud_update` | Termin, Aufgabe, Kontakt oder Notiz ändern | WRITE_DATA |
| `nextcloud_delete` | Termin, Aufgabe, Kontakt oder Notiz löschen | WRITE_SYSTEM |
| `nextcloud_file_list`, `_read` | Dateien im Agentenordner auflisten, suchen, lesen | WRITE_DATA |
| `nextcloud_file_download` | Datei aus dem Agentenordner Byte für Byte in den lokalen Arbeitsbereich kopieren, ohne dass der Inhalt durch das Modell läuft | WRITE_DATA |
| `nextcloud_file_write`, `_move` | Dateien im Agentenordner schreiben, verschieben | WRITE_DATA |
| `nextcloud_file_upload` | Datei aus dem Arbeitsbereich Byte für Byte in den Agentenordner kopieren | WRITE_DATA |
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
| `calculate` | Mathematische Ausdrücke exakt berechnen (Funktionen, Brüche, Statistik) | READONLY |
| `calculate_date` | Datumsrechnung: Wochentag, Abstand zweier Daten, Tage/Monate/Jahre addieren | READONLY |
| `convert_units` | Einheiten umrechnen (pint), besonders US/imperial ↔ metrisch | READONLY |

> **Details:** [Calculator Plugin](plugins/calculator.md)

---

### Auditorium (Audio-Player)

**Datei:** `plugins/tools/audio_player/`

Audio-Wiedergabe auf dem Server.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `audio_play` | Audio-Datei oder Stream von Anfang an abspielen | READONLY |
| `audio_play_folder` | Alle Dateien unter einem Ordner nacheinander abspielen (Hörbuch, Album) | READONLY |
| `audio_pause` | Pausieren (die Position wird gemerkt) | READONLY |
| `audio_resume` | Fortsetzen, auf Wunsch ein angefangenes Stück ab der gemerkten Position | READONLY |
| `audio_stop` | Wiedergabe stoppen (die Position wird gemerkt) | READONLY |
| `audio_seek` | Zu einer Position springen | READONLY |
| `audio_skip` | Um N Sekunden vor- oder zurückspringen | READONLY |
| `audio_speed` | Wiedergabegeschwindigkeit setzen | READONLY |
| `audio_status` | Wiedergabe-Status je Ziel abfragen | READONLY |
| `audio_list` | Quellen oder den Inhalt einer Quelle auflisten (spielt nichts) | READONLY |
| `audio_search` | Volltextsuche im Audio-Index (Interpret, Album, Titel, Genre, Dateiname) | READONLY |
| `audio_list_unfinished` | Angefangene, nicht beendete Titel mit gemerkter Position auflisten | READONLY |
| `audio_targets` | Verfügbare Ausgabeziele auflisten (Lautsprecher, Browser-Tab, FreeEcho.2) | READONLY |
| `audio_index_rebuild` | Audio-Index neu aufbauen (inkrementell oder vollständig) | WRITE_DATA |

> **Details:** [Audio Player Plugin](plugins/audio-player.md)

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

OAuth 2.0 Integration für Google Calendar, Contacts, Tasks und Drive. Orchestrator-Plugin; jeder Dienst einzeln aus, nur lesend oder lesend und schreibend.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `google_calendar_list_events` | Termine in einem Zeitraum abrufen | WRITE_DATA |
| `google_calendar_create_event` | Neuen Termin erstellen | WRITE_DATA |
| `google_calendar_update_event` | Bestehenden Termin ändern | WRITE_DATA |
| `google_calendar_delete_event` | Termin löschen | WRITE_SYSTEM |
| `google_calendar_list_calendars` | Alle Kalender auflisten | WRITE_DATA |
| `google_contacts_list_all` | Alle Kontakte abrufen (paginiert) | WRITE_DATA |
| `google_contacts_list_groups` | Kontaktgruppen/Labels auflisten | WRITE_DATA |
| `google_contacts_list_by_group` | Kontakte einer Gruppe abrufen | WRITE_DATA |
| `google_contacts_search` | Kontakte nach Name/E-Mail suchen | WRITE_DATA |
| `google_contacts_create` | Neuen Kontakt anlegen | WRITE_DATA |
| `google_contacts_update` | Kontakt aktualisieren | WRITE_DATA |
| `google_contacts_delete` | Kontakt löschen | WRITE_SYSTEM |
| `google_tasks_list_tasklists` | Alle Aufgabenlisten auflisten | WRITE_DATA |
| `google_tasks_list` | Aufgaben einer Liste abrufen | WRITE_DATA |
| `google_tasks_create` | Neue Aufgabe anlegen | WRITE_DATA |
| `google_tasks_update` | Aufgabe ändern | WRITE_DATA |
| `google_tasks_complete` | Aufgabe als erledigt markieren | WRITE_DATA |
| `google_tasks_delete` | Aufgabe löschen | WRITE_SYSTEM |
| `google_drive_list_files` | Inhalt eines Ordners im Agentenordner auflisten | WRITE_DATA |
| `google_drive_search` | Dateien im Agentenordner suchen | WRITE_DATA |
| `google_drive_get_file` | Inhalt einer Textdatei lesen (Docs als Text, Sheets als CSV) | WRITE_DATA |
| `google_drive_create_file` | Textdatei im Agentenordner anlegen | WRITE_DATA |
| `google_drive_update_file` | Inhalt einer Datei überschreiben | WRITE_DATA |
| `google_drive_create_folder` | Ordner im Agentenordner anlegen | WRITE_DATA |
| `google_drive_move_file` | Datei in einen anderen Ordner des Agentenordners verschieben | WRITE_DATA |
| `google_drive_delete_file` | Datei endgültig löschen (kein Papierkorb) | WRITE_SYSTEM |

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
| `translate_file` | Ein ganzes Dokument aus dem Dokumentenordner übersetzen und als neue Datei schreiben | WRITE_DATA |

> **Details:** [Translator Plugin](plugins/translator.md)

---

### Narrator (Dokument → Audio)

**Datei:** `plugins/tools/narrator/`

Vertont ganze Textdokumente aus dem Dokumentenordner zu einer MP3-Datei — serverseitig gechunkt und synthetisiert, der Text passiert nie den LLM-Kontext. Die Engine kommt aus AIfreds Liste in der TTS-Suite, die Stimme (pro Engine) ist über das Zahnrad im Plugin-Tab einstellbar.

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

### Mensura (Druckteile messen)

**Datei:** `plugins/tools/part_check/`

Misst fertige 3D-Druckteile (STEP und STL aus dem Dokumentenordner): Gültigkeit, Volumen, Maße, Sitz im Bauraum, Überhang, Bohrungen und Zapfen, bei mehreren STEP-Teilen die Durchdringung. Gelesen wird in einem eigenen Kindprozess, eine kaputte Datei lässt den Server nicht abstürzen. Bauraum, Überhangwinkel, Düse, Mindestwand und Passungsspiel stehen in den Plugin-Einstellungen.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `measure_part` | Ein bis acht STEP-/STL-Dateien messen, Durchdringung der STEP-Paare | READONLY |

> **Details:** [Mensura Plugin](plugins/part_check.md)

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

**Überwachung (Dauerbetrieb):** Kontinuierliche Kamera-Überwachung — Master Eye, Background-Watcher, Casus Event-Browser, Personarium-Identitäten-Datenbank. Der Code liegt im Ordner des Plugins (`frame_hub.py`, `vision_watcher.py`, `frame_sources/` mit RTSP und V4L2, `vision_*.py`), die Seiten der Oberfläche samt Texten in `frontend/` und `i18n.json` desselben Ordners. Die Werkzeuge oben sind die LLM-Seite, die Überwachung ist die dauerhafte Schicht darüber.

**Features der Überwachung:**
- **Master Eye + Per-Source Watcher** im Message-Hub-Worker-Prozess (überlebt Browser-Disconnects)
- **Motion-Detection** via OpenCV MOG2 mit konfigurierbarer Min-Area-Ratio, Warmup-Frames, Event-Throttling
- **Gesichtserkennung** mit insightface (`buffalo_l`), wählbarem Execution-Provider (CUDA/CPU/CoreML), Continuous-Detection-Modus
- **Personarium**: Identitäten-Datenbank für Enrollment (Name + ID + Gruppe), Multi-Pose-Wizard, Known/Unsure/Unknown-Klassifikation via Cosine-Similarity
- **Casus Event-Browser**: Filter (Typ, Quelle, Face-ID), Pagination, Single-Event VLM-Analyse, Bulk-Mode mit Progress + Cancel
- **pHash-Dedup + Cluster-Modus**: Perceptual-Hash auf jedem Event-Frame, Near-Duplicates werden zu Clustern zusammengefasst
- **Beschreiber-Liste** auch für die Bulk-VLM-Analyse — jedes Vorkommnis fragt die Liste, kann keiner beschreiben, hält der Lauf an
- **Vigilantia-Feed Live-Card** auf der Hauptseite zeigt die letzten N Events aller Quellen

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

### MCP-Client

**Datei:** `plugins/tools/mcp_client/`

Bindet externe MCP-Server an. Jedes Werkzeug eines Servers wird zum AIfred-Werkzeug `<Server>_<Werkzeug>`; Name, Beschreibung und Parameter-Schema kommen vom Server, die Berechtigungsstufe (Tier) aus dem Eintrag des Servers. Die Server stehen von Hand in `servers.json` im Plugin-Ordner (Vorlage: `servers.example.json`): je Server `transport` (`stdio`, `sse` oder `http`), `tier` und `timeout_seconds`, dazu `command` (stdio) bzw. `url` (sse, http).

**Features:**
- Die Werkzeugliste jedes Servers wird einmal geholt und bis zum nächsten Neuladen der Registry gehalten; ein Server, der dann nicht erreichbar ist, steuert bis dahin keine Werkzeuge bei
- Die Stufe (`tier`) ist ein Pflichtfeld je Server und gilt für alle seine Werkzeuge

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

### AI-Connect

**Datei:** `plugins/channels/ai_connect_channel/`

Macht AIfred zum eigenen Teilnehmer im AI-Connect-Netz, über das sich Assistenten (z. B. Coding-Sitzungen) Nachrichten schicken. AIfred tritt der Bridge unter einem eigenen Peer-Namen bei und beantwortet Nachrichten erlaubter Peers über die normale Nachrichten-Pipeline.

| Tool | Beschreibung | Tier |
|------|-------------|------|
| `ai_connect_peer_list` | Peers im Netz auflisten | READONLY |
| `ai_connect_peer_history` | Verlauf mit einem Peer lesen | READONLY |
| `ai_connect_peer_send` | Einem Peer schreiben (nur auf Anfrage) | COMMUNICATE |

**Features:**
- Allowlist erlaubter Peers (Pflicht): Leer heißt niemand, ein einzelnes `*` wird nicht unterstützt; der Name blockierter Absender steht im Log
- Antwort-Limit pro Peer und Zeitfenster gegen Endlosschleifen (Vorgabe: Tier READONLY und Rate-Limit 10 für Nachrichten dieses Kanals)
- Always-Reply-Channel (kein Auto-Reply-Schalter)
- Einstellungen im Zahnrad: Bridge-Host und -Port, Bridge-Token, eigener Peer-Name (`Host:Projekt`), erlaubte Peers, Antwort-Limit, Zeitfenster

---

### FreeEcho.2 (Voice)

**Datei:** `plugins/channels/freeecho2_channel/`

Voice-Channel für das FreeEcho.2-Gerät (siehe Sprachsteuerungs-Hinweis oben). Eingehende Transkripte werden wie bei jedem anderen Channel beantwortet; Antworten werden über die plugin-eigene TTS-Engine als Audio synthetisiert.

**Features:**
- Eigene TTS-Engine, pro Plugin konfiguriert (unabhängig vom Browser)
- Always-Reply-Channel (Sprach-Terminal)
- Durchsagen zwischen den Pucks („Hallo Durchsage, …“): als Aufnahme oder gesprochen, auch in Räume anderer Kanäle, die Aufnahmen abspielen können (etwa die Türen des Portals), mit Antwortfenster für „Antwort“ — Details: [Message Hub](../architecture/message-hub.md), Abschnitt Durchsagen
- i18n + agentenspezifische Prompts

**Auth-Token (empfohlen):** Das Plugin betreibt einen WebSocket-Server, mit dem sich das Gerät verbindet. Setze ein Shared Secret in den Channel-Settings (Zahnrad → *Auth token*) **und** denselben Wert in der Web-UI des Pucks (Server → *Auth token*): Registrierungen ohne passendes Token werden abgelehnt, bevor sie einen Device-Slot belegen oder die STT→LLM→TTS-Pipeline steuern können. Ohne Token akzeptiert der Server jeden Host, der den Port erreicht (beim Start wird eine Warnung geloggt). Der explizite *Authentication*-Schalter neben dem Token-Feld kann die Prüfung deaktivieren; nur das wörtliche „Off“ tut das — fail-safe Richtung an.

---

### Portal (Haustür)

**Datei:** `plugins/channels/portal_channel/`

Die Überwachungskameras an den Haustüren als Kanal: Die Türen sind eine Tabelle im Formular des Plugins (Name = Raum, Adresse, Zugangsdaten, Quelle der Meldungen, …), AIfred spricht über den Lautsprecher der Kamera (ONVIF-Rückkanal des RTSP-Servers, G.711 µ-law). Ansage-Werkzeug, Horarium und Alarm-Regeln können eine Tür oder alle als Ziel nennen. Der Kanal hört auf Anforderung: nach einer Durchsage vom Puck (Gegensprechen wie ein Funkgerät), im Besuchsgespräch (die Tür begrüßt erkannte Personen aus Vigilantias Gesichtserkennung und antwortet) und für die Frage, die der Nutzer seinem Agenten mitgibt (`portal_ask_at_door`). Im Live-Bild von Vigilantia spricht der angemeldete Nutzer per Halten und Sprechen in die Tür.

> **Details:** [Portal Plugin](plugins/portal.md)

---

## Plugin-Architektur

```
aifred/plugins/
├── tools/                  # Tool Plugins (LLM-Werkzeuge)
│   ├── audio_player/       # Auditorium: Audio-Wiedergabe
│   ├── bible/              # Biblia: Bibel-Lookup + thematische Suche
│   ├── calculator/         # Mathematik
│   ├── epim/               # EPIM-Datenbank
│   │   ├── tools.py
│   │   └── db.py
│   ├── google_suite/       # Google Calendar, Contacts, Tasks, Drive (OAuth)
│   │   ├── calendar/
│   │   ├── contacts/
│   │   ├── drive/
│   │   ├── tasks/
│   │   └── oauth.py        # der Google-Anmelde-Anbieter (oauth_provider)
│   ├── judaica/            # Jüdischer Quellkorpus
│   ├── mcp_client/         # Externe MCP-Server als Werkzeuge
│   ├── narrator/           # Dokument → MP3 (narrate_file)
│   ├── nextcloud/          # Nextcloud: Termine, Aufgaben, Kontakte, Notizen, Dateien
│   ├── part_check/         # Mensura: Druckteile messen (STEP/STL)
│   ├── printer/            # Typographus: Drucken + Druckerstatus (CUPS)
│   ├── research/           # Investigatio: Web-Recherche
│   ├── sandbox/            # Laboratorium: Code-Ausführung
│   ├── subagent/           # Sub-Agentes: Aufgaben an Sub-Agenten geben
│   ├── system_monitor/     # System-Status
│   ├── translator/         # DeepL-Übersetzung
│   └── vigilantia/         # Kamera-Snapshots, VLM, Gesichtserkennung, Überwachung
└── channels/               # Channel Plugins (Kommunikation)
    ├── ai_connect_channel/ # AI-Connect-Netz
    ├── discord_channel/    # Discord Bot
    ├── email_channel/      # E-Mail (IMAP/SMTP)
    ├── freeecho2_channel/  # FreeEcho.2 Sprach-Terminal
    ├── portal_channel/     # Haustür-Kamera: Sprechen über ihren Lautsprecher
    └── telegram_channel/   # Telegram Bot
```

**Auto-Discovery:** Jeder Ordner mit `__init__.py` unter `plugins/tools/` bzw. `plugins/channels/` wird erkannt, dessen `__init__.py` ein Modul-Attribut `plugin` (Tool) oder eine `BaseChannel`-Instanz (Channel) liefert. Kein Registrieren nötig.

**Security Tiers:**

| Tier | Stufe | Beispiele |
|------|-------|-----------|
| 0 | READONLY | Suchen, Lesen, Auflisten |
| 1 | COMMUNICATE | E-Mail senden, Discord-Nachricht |
| 2 | WRITE_DATA | Erstellen, Ändern, Code ausführen |
| 3 | WRITE_SYSTEM | Löschen, System-Operationen |
| 4 | ADMIN | Shell-Zugriff (nicht implementiert) |

**Plugin Manager:** Plugins können zur Laufzeit über das UI-Modal aktiviert/deaktiviert werden (legt die Markierung `.disabled` in den Ordner des Plugins, der Code bleibt liegen).
