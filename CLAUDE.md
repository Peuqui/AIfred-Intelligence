# Projekt-spezifische Regeln für AIfred-Intelligence

(Allgemeine Regeln siehe ~/.claude/CLAUDE.md — dort stehen u. a. Git-Workflow, keine
Fallbacks und keine Backward-Compatibility, Keep It Simple bei Race Conditions und Edge Cases)

---

## ⚠️ Plugin-Atomarität (Architektur-Entscheidung 2026-08-11)

Plugins (`aifred/plugins/`) sind eigenständige, atomare, modulare Gebilde:

- **Plugin → Plugin: VERBOTEN** — kein Import und keine Code-Abhängigkeit
  zwischen Plugins (Python wie Oberfläche). Wird ein Plugin abgeschaltet, darf keine Kette brechen. Braucht ein
  Plugin etwas von einem anderen, geht das über eine Schnittstelle des Kerns, die kein Plugin kennt: Das eine meldet
  sich (Attribut, Hook), das andere fragt den Kern. Muster: `lib/media_library.py` (der Player meldet
  `media_library`, der FreeEcho.2-Kanal meldet darüber Positionen und setzt fort; Player aus → der Kern liefert
  `None`). Wächter: `test_no_plugin_imports_another_plugin` in `tests/test_core_names_no_plugin.py`.
- **Kern → Plugin: VERBOTEN** (Peuqui 30.11.2026) — der Kern (`aifred/lib`, die Seiten des Frontends,
  die Kern-Texte in `aifred/lib/i18n`) importiert kein Plugin und nennt keins beim Namen: kein Import,
  kein Querverweis, kein Link, auch kein Hinweistext („…in den Einstellungen des FreeEcho.2-Plugins“).
  Ein Plugin kann aus sein oder fehlen, der Kern ist immer da. Was ein Plugin zu einer Kernstelle
  beitragen will (Text, Liste, Name), meldet es selbst über einen Hook (Muster: `status_tables`,
  `table_settings`). Plugin → Kern-Verweise sind erlaubt („…die Stimme ‚Ansagen‘ auf der Seite Audio“).
  Entschieden 30.11.2026: **Horarium ist Kern** (der Kanal `scheduler` trägt auch Alarme und Meldungen). Seit
  Paket 7 (01.12.2026) auch seine Chat-Werkzeuge `horarium_create/_list/_update/_delete` (`lib/horarium_tools.py`,
  vorher das Plugin `horarium`; Prompts in `prompts/tools/` und `prompts/<lang>/horarium_tools/`); statt eines
  Plugin-Schalters hat die Jobs-Seite den Schalter **„Horarium pausiert“** (`settings.json` → `horarium_paused`,
  `scheduler.set_horarium_paused`): keine Läufe nach Plan, „Jetzt ausführen“ 409, die Termine der Pause entfallen;
  die Chat-Werkzeuge bleiben. Die Schleife ist ein Hintergrundteil des Kerns (`plugin_background._core_parts`).
  **Die Werkzeuggruppen des Kerns** (Bilder, Dokumente, Horarium) stehen an EINER Stelle,
  `lib/core_tool_groups.py` (`CORE_TOOL_GROUPS`); Agenten-Editor, Werkzeugkasten, Legende der Delegation, Schicht 10
  des System-Prompts und Statuszeile lesen nur dort. Eine neue Kern-Gruppe kommt nur dort hinzu. **Vigilantia und der Audio-Player sind echte Plugins** und ziehen
  samt ihrem Code unter `aifred/lib` aus dem Kern aus; der Audio-Player ist ausgezogen (Paket 5b, 01.12.2026), der
  Code, die Endpunkte, Konstanten (`config.py` des Plugins), Prompts und Texte von Vigilantia ebenso (Paket 5c-4,
  01.12.2026), seine Seiten, Hilfen und deren Texte ebenso (Paket 5c-5, 01.12.2026; `frontend/` und `i18n.json` des
  Plugins). Im
  Kern bleibt allgemeine Audio-Technik: die Senken-Schnittstelle `lib/audio_channels` (`AudioOutputChannel`,
  `ResolvedSource`, `channel_sinks()`), `loudness`, `mpv_ipc`, `audio_processing` (Sprachausgabe, Diktat).
  Entschieden 01.12.2026 (5c-2c): Bilder der Unterhaltung (Uploads, was `read_file` vorbereitet, Screenshots in der Chat-Ausgabe)
  beschreibt das Kern-Werkzeug `describe_image` (`lib/image_describe.py`, Regel A, nur die Ordner der eigenen
  Sitzung), Kamerabilder das Werkzeug `vigilantia_analyze` des Plugins (Regel B, nur seine Ordner). Der Alarmbus
  (`lib/alert_bus.py`) ist Kern: Ein Plugin speist Meldungen als `AlertEvent` ein (Anhänge `envelope.Attachment` mit
  eigener Beschriftung, optional ein eigener Beschreiber); Bus und Kanäle kennen keine Kamera-Begriffe.
  Entschieden 01.12.2026 (Paket 6a): Die Websuche-Pipeline liegt im Plugin `research`, Ausführung (bubblewrap) und
  Rendern (`render_html`) im Plugin `sandbox`, Firebird nur im Plugin `epim`. Kern bleiben der Ausgabeordner der
  Sitzung (`lib/chat_output.py`, `data/chat_output/`, seit 6b neutral benannt), das Kontextfenster (`lib/context_window.py`) und die
  Teilauftrags-Technik (`lib/task_run.py`, `TaskSession`; Horarium baut darauf, das Plugin `subagent` ist die Hülle).
  Eigene Bestände im Dokumentenordner meldet ein Plugin selbst (`separate_document_folders`).
  Entschieden 01.12.2026: **Die Dateiwerkzeuge des Dokumentenordners sind Kern** (`lib/document_tools.py`, vorher das
  Plugin `workspace`, „Scriptorium“): `read_file`, `write_file`, `patch_file`, `search_in_file`, `list_files`,
  `create_folder`, `copy_file`, `move_file`, `rename`, `delete_file`, `delete_folder`, `index_document`,
  `search_documents`, `list_indexed`, `list_orphaned`, `chromadb_stats`, `chromadb_clear`. Der Kern braucht Dateien an
  vielen Stellen (Akte der Aufträge `lib/job_notes.py`, Dateiverwaltung, Mitschriften von `task_run`, Bilder aus
  Dateien für `describe_image`, der Prüfer der Rezension); sie sind nicht abschaltbar und auch bei allen Plugins aus
  da, nur im Kontext des Eigentümers. Beschreibungen in `prompts/tools/`, Anleitungen in `prompts/<lang>/document_tools/`
  (`prompt_loader.load_tool_instructions`, derselbe Lader wie für Plugins), Gruppe „Scriptorium“ im Agenten-Editor.
- **Die Oberfläche eines Plugins liegt in seinem Ordner** (Peuqui 30.11.2026, seit Paket 5a): `frontend/plugin.ts`
  meldet Seiten (Route und Menüeintrag, `after` = der Kern-Eintrag davor; auch mit Reitern als Unterseiten) und Teile
  für benannte Steckplätze der Kern-Seiten (`<PluginSlot name="…">`, der Kern nennt nur den Platz), dazu seine Hilfen
  (`PluginHelp` für den Kern-Knopf `HelpButton`); `frontend/src/lib/pluginFrontends.ts` sammelt sie beim Bauen per
  `import.meta.glob` ein, der Ordnername ist der Plugin-Name. Gezeigt wird alles nur, solange das Plugin an ist, mit
  zwei Ausnahmen: ein Datenschutz-Teil der Seite (`whileOff`: gespeicherte Daten über Menschen einsehen und löschen)
  bleibt bei aus unter dem Hinweis, und Filme spielen in Sprechblasen weiter (schon geschriebener Text; die Film-Ordner
  meldet das Plugin auf dem Server, `UploadFolder.films`, der Plugin-Überblick liefert sie, an oder aus). Seine Texte stehen in seiner `i18n.json` und kommen im Frontend als
  `<plugin>.<key>` an (`GET /app/i18n/{lang}`; kein Kern-Schlüssel hat einen Punkt; die Texte eines kaputten Plugins
  fallen weg, laut im Log, statt die ganze Oberfläche samt Login zu sperren); Texte, die auch Kern-Seiten nutzen, liest
  es mit dem Kern-Schlüssel. Seine Farben stehen in seiner `theme.json` und kommen als `--<plugin>-<name>` in
  `/app/theme.css`; `aifred/theme.py` bleibt die einzige Quelle der Kern-Farben. Plugin-Dateien holen Kern-Module als
  `@core/…`; ihre Tests (`*.test.ts`) findet vitest dort. Keine Namenslisten im Kern, die Seiten ein- oder ausblenden.
  Wächter: `tests/test_core_names_no_plugin.py` (Oberfläche, Kern-Texte, der Text von `aifred/lib/**/*.py` und die
  Prompts der Kern-Werkzeuge, ohne Ausnahme: die Ausnahmelisten `STILL_NAMED` und `STILL_NAMED_IN_CODE` sind mit
  Paket 7 leer geworden und entfallen; ein
  Fremdwort, das wie ein Plugin heißt, nimmt `FOREIGN_PHRASES` in seiner engsten Wendung aus, z. B. `sandbox="allow-scripts"`,
  nie das bloße Wort). Seit Paket 8a (02.12.2026) auch außerhalb von `aifred/lib`: Umgebungsvariablen eines Plugins
  (was sein Code liest oder setzt, die Schlüssel seines Formulars) nennt der Kern nirgends (`aifred` ohne Plugins,
  `frontend/src`, `scripts`, `systemd`, `docker`, `.env.example`); ein Plugin darf lesen, was der Kern erklärt: seine
  Einstellungen in `lib/config.py` und wenige geteilte Variablen des Prozesses (`SHARED_ENVIRONMENT`: `AIFRED_CLI_MODE`,
  `HOME`, `PATH`); ein Kern-Text, den nur ein Plugin benutzt,
  gehört in dessen `i18n.json` (Ausnahme: das Vokabular `error_source_*` der Kern-Schnittstelle `DocumentSourceError`);
  jedes Plugin nennt seine Fremdnamen (Anbieter, Dienste, Protokolle, Anzeigename als Kanal) in `foreign_names.json`
  seines Ordners, der Kern nennt keinen davon als eigenes Wort. Ein Plugin bringt seine Hilfsskripte in `scripts/`
  seines Ordners mit. Pilot: der Vorleser. Seit Paket 8c (02.12.2026) bringt ein Plugin auch seine Installation mit:
  `requirements.txt` (nur, was der Kern nicht schon hat, gepinnt), `requirements-nodeps.txt`, `install.sh` (Systempakete,
  eigene Container als eigenes Compose-Projekt im Ordner, Prüfungen; von `scripts/install-all.sh` in Schritt 2g gesourct);
  `scripts/plugin-files.sh` sammelt sie ein, der Installer installiert alle Plugins. Eine Bibliothek ohne Stubs bekommt
  ihre mypy-Ausnahme am Import im Plugin, nicht in `mypy.ini`. Wächter: `tests/test_plugin_installation.py`.
- **Abschalten = Markierung, nie Verschieben** (seit 06.11.2026): Der Plugin-Manager
  legt `.disabled` in den Ordner des Plugins (gitignoriert, gilt nur auf diesem
  Rechner); die Registry lädt es dann nicht. Der Code bleibt unter `plugins/tools/`
  bzw. `plugins/channels/`, seine Tests laufen immer. Vorher wurde das Verzeichnis
  nach `plugins/disabled/` verschoben: Git sah die Dateien als gelöscht, und die
  Tests des Plugins fanden es nicht. Die Module eines Plugins bleiben beim Umschalten geladen (seit 01.12.2026; vorher
  entfernte jedes Umschalten alle Module unter `aifred.plugins.tools` und der nächste Import baute einen zweiten
  Watcher, FrameHub, Gesichts-Arbeitsprozess, Player daneben): Was beim Ausschalten enden muss, beendet das Plugin
  selbst in `on_switched_off` und über seine Hintergrundteile; neuer Code eines Plugins wirkt erst nach einem Neustart.
- **Aus heißt aus** (Peuqui 14.11.2026): Ist ein Plugin abgeschaltet, ist alles aus, was nur ihm gehört,
  sofort beim Umschalten und ebenso beim Dienststart. Jedes Tool-Plugin nennt seine Hintergrundteile selbst
  (`background_parts()` → `BackgroundPart`, optional `on_switched_off()` / `on_switched_on()`, beim Start und Ende des Servers
  `on_startup()` / `on_shutdown()`, an oder aus); EINE Stelle,
  `lib/plugin_background.sync_background_parts()`, gleicht sie an den Plugin-Zustand an (Start und nach jedem
  Umschalten in `plugin_admin`). Ein Kanal ist an, wenn sein Hauptschalter `monitor` in `channel_toggles` an ist
  (`plugin_registry.channel_is_on` / `on_channels` / `require_channel_on`): aus heißt kein Listener, keine
  Werkzeuge, kein Senden, nicht als Ziel angeboten. Endpunkte, die nur einem Plugin gehören, hängen an dessen
  Router, den das Plugin als `api` meldet (`PluginApi`; eingehängt im Bauschritt `api.build_api`, nicht beim Import), und
  antworten bei aus mit 409, nach der Prüfung des Aufrufers (Cookie oder
  das Token, das der Router als `service_token` meldet). Was mehrere nutzen, ist
  Kern und bleibt (Bildbeschreiber im Chat, Dokumentablage). Einzige Ausnahme, **nur für den Datenschutz** (Peuqui
  01.12.2026: Datenschutz geht vor „aus heißt aus“): Einsicht in gespeicherte Daten über Menschen und ihr Löschen
  meldet das Plugin als `PluginApi.privacy` (eingehängt ohne Schalter-Prüfung, nur hinter dem Login-Cookie), das Löschen
  nach Aufbewahrungsfrist als `BackgroundPart(…, privacy=True)` (läuft auch bei aus); nichts anderes gehört dorthin.
  Das Bildmodell ist Kern (`lib/image_model.py`, `settings.json` → `image_model`: Modus, Platz freihalten, Ollama-Host,
  Keep-Alive, Kontext); ein Plugin meldet nur seinen Bedarf (`needs_image_model`), dann hält der Kern den Platz frei.
  Ein Kanal hat keine `.disabled`-Markierung.
- **Plugins pflegen sich selbst** (Peuqui 22.11.2026: „sonst kommt man in ein Rabbit Hole“): Was nur ein Plugin
  wissen kann (welche Felder geheim sind, welche Hintergrundteile es hat, wie es heißt …), meldet das Plugin selbst;
  der Kern fragt nur ab. Keine zentralen Listen über Plugin-Eigenschaften, die bei jedem neuen Plugin nachgezogen
  werden müssen (so fiel am 22.11. die Namensliste geheimer Argumente `_SENSITIVE_ARG_KEY_RE` weg).
- **Listen statt Einzelbelegung** (Peuqui 05.12.2026): Wo es mehrere Exemplare geben kann (Kameras, Türen,
  Konten, Räume), führt ein Plugin von Anfang an eine Liste mit einem Namen je Eintrag, nie genau eins. Muster:
  `TableSetting` im Formular des Plugins (Portal: Tabelle der Türen), Vigilantias `rtsp_cameras`.
- **Plugin → aifred/lib: ERLAUBT und erwünscht** — lib ist Kern-Infrastruktur
  und immer da. Gemeinsame Logik zweier Plugins wird als lib-Helper
  konsolidiert, niemals per Plugin-Import geteilt.
- Duplikate zwischen Plugins sind KEIN Refactoring-Grund, solange die
  gemeinsame Logik (noch) nicht in lib lebt — niemals als Fix ein Plugin
  aus dem anderen importieren lassen.

---

## Bereits integrierte Features (NICHT vergessen!)

- **ChromaDB** (Docker, Daten in `data/chromadb/`) - Dokumente (`aifred_documents`) + Agent-Memory (`agent_memory_*`). KEIN Web-Research-Cache — bewusst entfernt, jede Recherche läuft frisch
- **RAG über Dokumente** - agentengetrieben per `search_documents`-Tool (kein Auto-Inject); Hochgeladenes im lokalen Ordner wird von selbst indexiert, von Agenten Erzeugtes nur über `index_document`, aus einer Quelle wie Nextcloud nur, was der Benutzer dort anklickt (ihre Dateien liegen hinter einer höheren Stufe als die Suche). Löschen nimmt den Index mit, Umbenennen und Verschieben ziehen ihn um (`DocumentStore.rename_document`, die Abschnitts-IDs tragen den Namen). Gesucht wird immer über alle Abschnitte, nach Bedeutung und Wortlaut zugleich (`lib/document_search_index.py`, exakt im Arbeitsspeicher, nie über den Näherungs-Index von ChromaDB); ohne Ordner lässt `search_documents` Bibel und Judaica aus (die Plugins melden ihre Ordner selbst: `separate_document_folders`)
- **History Compression** - Automatische Kompression (siehe unten)
- **Nextcloud** - Kalender, Aufgaben, Kontakte, Notizen, Dateien (`plugins/tools/nextcloud`); EPIM gleicht selbst ab, Löschungen trägt der Hintergrundteil `epim_deletion_sync` des Plugins EPIM nach, den Server erreicht er nur über den Kern (`lib/groupware.py`, Nextcloud meldet `groupware`; seit Paket 8b statt `scripts/epim_deletions_to_nextcloud.py` mit systemd-Timer)
- **E-Mail** - `email` (AIfreds Postfach), `email_readonly` (privates Postfach), Anhänge über die Parser des Dokumenten-Index, Scans über den Bildbeschreiber. Die Suche läuft über einen lokalen Index je Postfach (`email_channel/mail_index.py`, unter `~/.cache/aifred/mail_index`, außerhalb der Sicherung), weil der Mailserver nur ganze Wörter findet
- **Multi-Backend Support** - llama.cpp und vLLM (beide via llama-swap), Ollama, Cloud-APIs
- **Thinking Mode** - Chain-of-Thought für Qwen3 Modelle
- **Message Hub** *(WIP)* - Background-Worker für externe Kanäle (E-Mail, Discord, Telegram, FreeEcho.2, AI-Connect). Architektur: [docs/de/architecture/message-hub.md](docs/de/architecture/message-hub.md)

---

## Projekt-Struktur

### Wichtige Verzeichnisse
- `aifred/server.py` - der Server (`venv/bin/python -m aifred.server`): API, Vue-Oberfläche, `/_upload/`, `/vendor/`
- `aifred/lib/api/` - die HTTP-API (FastAPI), unter `/api`
- `frontend/` - die Oberfläche (Vue 3, Vite, TypeScript); Build nach `frontend/dist`, ausgeliefert unter `/api/app/`
- `aifred/lib/` - Kern-Bibliotheken (IMMER hier zuerst suchen!)
  - `turn_service.py` - ein Zug: Nachricht bis zur fertigen Antwort, im Server, mit oder ohne Tab
  - `turn_debate.py` - die Diskussionsmodi (Plätze: Verfasser, Kritiker, Richter; `debate_seats.py`)
  - `mode_lineups.py` - die Besetzung je Modus (`apply_config_changes`, `public_config`), die EINE Stelle für Config-Änderungen einer Sitzung
  - `session_events.py` - Ereignisstrom je Sitzung (den die Tabs lesen)
  - `prompt_loader.py` - Prompt-Handling
  - `message_builder.py` - Message-Formatting
  - `message_hub.py` - Message Hub Worker-Management
  - `envelope.py` - InboundMessage/OutboundMessage Dataclasses
  - `routing_table.py` - SQLite Routing Table (Kanal → Session)
  - `message_processor.py` - Processing Pipeline (Message → Engine → Reply)
  - `embeddings.py` - bge-m3-Embedding-Function für die ChromaDB-Collections
  - `document_search_index.py` - Suche über jeden Abschnitt: Vektorabstand + Wortindex, zusammengeführt nach Rang
  - `text_search.py` - Wörter für FTS5 mit Trigrammen, gemeinsam für Dokumentensuche und Mail-Index
  - `context_window.py` - Kontextfenster je Agent und Modell (die Recherche-Pipeline `run_web_search` liegt im Plugin `plugins/tools/research/pipeline.py`)
- `prompts/de/` und `prompts/en/` - Alle Prompts (NICHT hardcodiert im Code!)
- `aifred/backends/` - LLM-Backend Adapter; EINE Werkzeugschleife für alle (`tool_loop.py`), ein Backend liefert nur `stream_round()` (Stücke aus `round_pieces.py`)

### Architektur
- Python-Server (FastAPI unter uvicorn, ein Prozess, ein Port) mit Vue-3-Oberfläche; Plan und Stand des
  Umbaus von Reflex: `docs/de/architecture/vue-migration/README.md`
- Backends: llama.cpp und vLLM (beide via llama-swap), Ollama, Cloud-APIs (Claude, Qwen, DeepSeek, Kimi)
- Multi-Agent System: AIfred ist der Grundagent; in den Diskussionsmodi nimmt jeder Agent einen Platz ein
  (Verfasser, Kritiker, Richter); jeder Modus merkt sich seine Besetzung (`lib/mode_lineups.py`), zuletzt Gewähltes
  gilt global, es gibt keine Vorgabe: ein nie gewählter Platz bleibt leer und der Zug wird abgelehnt

---

## Code-Konventionen

### History Compression Algorithmus

Die History-Kompression verwendet folgende Schwellenwerte (konfigurierbar in `config.py`):

| Parameter | Wert | Beschreibung |
|-----------|------|--------------|
| `HISTORY_COMPRESSION_TRIGGER` | 0.85 (85%) | Bei dieser Context-Auslastung wird komprimiert (vor der Nachricht und in der Werkzeugschleife) |
| `HISTORY_COMPRESSION_TARGET` | 0.3 (30%) | Ziel nach Kompression (Platz für ~2 Roundtrips) |

**Ablauf (vor einer Nachricht, `summarize_history_if_needed`):**
1. Trigger bei 85% Context-Auslastung
2. Sammle älteste Messages (FIFO) bis remaining < 30%
3. Komprimiere gesammelte Messages zu einer Summary in einer eigenen Anfrage (`summarize_messages`), ohne Längenvorgabe und ohne Abschneiden: so knapp wie möglich, so ausführlich wie nötig; gestreamt, damit der Timeout zwischen Stücken gilt; feste Abschnitte (`utility/summary_sections`, die EINE Liste für Summary und Übergabe, Regeln in `utility/summary_rules`, eingebunden als `{sections}`/`{rules}` über `context_manager.summary_parts`)
4. Neue History = [Summary] + [verbleibende Messages]

**Im Zug (Werkzeugschleife, `tool_loop._Turn._compress`):** Erreicht die Schleife den Trigger,
wird zuerst **ohne Modell** (Stufe 1, wie Claude Codes Microcompact, `context_manager.clear_old_tool_results`) in allen Runden außer den letzten
`TOOL_LOOP_KEPT_ROUNDS` das Ergebnis jedes Aufrufs durch den Text ersetzt, den spätere Züge davon sehen
(`function_calling.history_result_text`, die Schleife führt `kept_results`: tool_call_id → Text; nur wo er kürzer ist,
die Aufrufe bleiben). Reicht das bis zum Ziel, ist die Kompression fertig. Sonst Stufe 2, die **Übergabe**: Das arbeitende Modell
schreibt sie in DERSELBEN Anfrage. An die (geleerten) Nachrichten wird nur eine Anweisung (Rolle user, Prompt `utility/handover`)
angehängt; System-Prompt, Verlauf und Werkzeugdefinitionen bleiben byte-gleich (Prefix-Cache des Servers), die Werkzeuge gehen mit,
dürfen aber nicht gerufen werden (`LLMOptions.forbid_tool_calls` → `tool_choice="none"`; Ollama: ein Aufruf kommt zurück und wird nicht
ausgeführt), Denken aus. Keine Längenvorgabe, kein Abschneiden. Neue Nachrichten: System, Übergabe als Kontext-Nachricht (`message_builder.context_message`),
Frage unverändert; Werkzeugrunden und früherer Verlauf entfallen. Die Übergabe-Runde ist keine Werkzeugrunde und nicht in der Blase.
Leere, abgeschnittene (`finish_reason=length`) oder fehlgeschlagene Übergabe: laut geloggt, die Nachrichten nach Stufe 1 bleiben.
Es übergibt immer das Modell, das gerade läuft; vor der Nachricht bzw. zwischen den Rednern einer Debatte fasst das Modell zusammen, das als Nächstes spricht; kein zweites Modell.
Wirkt nur auf die Nachrichten der Anfrage, nicht auf die gespeicherte History. Erst was danach noch über dem
Trigger liegt, beendet die Werkzeugphase (Prompt `utility/context_guard`).

**Token-Estimation:** Ignoriert `<details>`, `<span>`, `<think>` Tags und die Werkzeug-Notizen der Blase (`<div class="tool-note">`, `bubble.strip_tool_notes`); sie gehen nicht ans LLM

**Beispiele:**
- 7K Context: Trigger bei 5.950, Ziel 2.100
- 40K Context: Trigger bei 34.000, Ziel 12.000
- 200K Context: Trigger bei 170.000, Ziel 60.000

---

### Zahlenformatierung (WICHTIG!)
- **IMMER** `format_number()` aus `aifred/lib/formatting.py` verwenden
- Diese Funktion formatiert Zahlen locale-aware (DE: 1.000,5 vs EN: 1,000.5)
- **NIEMALS** f-Strings mit direkten Zahlen wie `f"{value:.1f}"` in User-facing Output
- Beispiel:
  ```python
  from .lib.formatting import format_number
  # RICHTIG:
  yield f"Model: {format_number(size_mb / 1024, 1)} GB"
  # FALSCH:
  yield f"Model: {size_mb / 1024:.1f} GB"
  ```

### lxml nur im lxml-Thread (seit 26.11.2026)
Alle Arbeit mit libxml2 (lxml, trafilatura, python-docx, openpyxl, python-pptx …) läuft in EINEM Thread:
`lib/lxml_thread.run_in_lxml_thread(func, …)` (synchron, aus einem Arbeits-Thread, nie auf einem Event-Loop).
`func` parst und liest fertig aus und gibt nur reine Python-Daten zurück; kein lxml-Objekt verlässt den Thread.
Hält eine Bibliothek ihre Bäume in Referenzzyklen (python-docx, python-pptx), nimmt man
`run_in_lxml_thread_freeing_cycles`, die die Zyklen noch im lxml-Thread freigibt. Netzwerk-I/O gehört nicht hinein.
Grund: Absturz mit SIGSEGV am 26.11. (zwei Threads gleichzeitig in libxml2). `tests/test_lxml_thread.py` meldet
jedes Modul, das eine solche Bibliothek importiert, ohne den lxml-Thread zu benutzen.

### Stellvertreter in Tests
Eine kleine Klasse statt des echten Objekts erbt für mypy von der echten Klasse und zur Laufzeit von
`object`, wenn eine echte Unterklasse nicht geht (sie hätte Methoden, die der Stellvertreter verweigern
muss, oder eine Dataclass verlangt im Konstruktor alle Felder):
```python
if TYPE_CHECKING:
    _ReadingBase = BrowserReading
else:
    _ReadingBase = object

class FakeReading(_ReadingBase):
    ...
```
mypy prüft dann Felder, geliehene Methoden und Überschreibungen gegen die echten; `Any` oder `cast`
würden nichts prüfen. Kein `# type: ignore[attr-defined]` für solche Zugriffe: `warn_unused_ignores`
meldet jede Ausnahme, die nichts mehr unterdrückt.

---

## ⚠️ Code-Qualitätsprüfungen (PFLICHT!)

**IMMER nach Code-Änderungen ausführen - KEINE Ausnahmen!**

**Tests haben ihr eigenes `data/`** (seit 14.11.2026): `tests/conftest.py` setzt vor jedem aifred-Import
`AIFRED_DATA_DIR` auf einen frischen Temp-Ordner (mit den drei Dateien, die das Repo in `data/` führt) und räumt
ihn am Ende weg; `config.DATA_DIR` liest die Variable. `tests/test_data_dir_isolated.py` schlägt an, wenn ein Test
wieder das echte `data/` benutzen würde. Vorher schrieben alle Testdateien in das `data/` des Checkouts.

ruff und mypy kommen aus `~/.venv/devtools/bin/`, nicht aus dem Projekt-venv. Die Typen des Projekts
und die Stubs (`types-*` in `requirements.txt`) bekommt mypy über `--python-executable`.

```bash
# 1. Syntax-Check (schnell, immer zuerst)
python3 -m py_compile aifred/DATEI.py

# 2. Linting mit Ruff
~/.venv/devtools/bin/ruff check aifred/DATEI.py

# 3. Type-Checking mit mypy (Code und Tests, rund 50 s)
~/.venv/devtools/bin/mypy aifred/ tests/ --python-executable venv/bin/python
```

**Mehrere Dateien auf einmal:**
```bash
~/.venv/devtools/bin/ruff check aifred/ tests/ scripts/
```

**Oberfläche** (in `frontend/`): `npm run build` (erzeugt vorher die API-Typen aus dem OpenAPI-Schema
des Servers, `src/api/schema.d.ts`, und prüft mit `vue-tsc`), `npx vitest run` (auch die Tests in
`aifred/plugins/tools/*/frontend/`).

**Breite `except`-Fänge (seit 06.11.2026):**
- Gefangen wird, was dort auftreten kann: Datenbank `sqlite3.Error`, Datei `OSError`,
  JSON-Datei `(OSError, ValueError)`, HTTP `httpx.HTTPError`, OpenCV `cv2.error`, Ollama
  `OLLAMA_ERRORS` (`lib/ollama_models.py`), mpv `PLAYER_ERRORS` (`audio_player/audio_manager.py`) /
  `STREAM_ERRORS` (`freeecho2_channel/audio_stream.py`).
- Kein Fang, wo der Aufgerufene selbst fängt oder der Aufrufer die Grenze ist (Tool-Fehler
  meldet `function_calling.py` dem Modell, mit Traceback im Log).
- `except Exception` nur an einer echten Grenze (Schleife, Rückruf, je Regel/Kamera/Ziel,
  Aktion mit sichtbarer Fehlermeldung) und immer mit Traceback: mit `logger` als
  `except Exception as e:  # <Grund>` plus `exc_info=True`, mit `log_message` als
  `# noqa: BLE001 — <Grund>` plus `log_exception(...)`. `tests/test_broad_except_reasons.py`
  lehnt jedes `noqa: BLE001` ohne „ — Grund“ ab.

**Bekannte Ignores (NICHT beheben):**
- `E402` in config.py: Import-Position (notwendig wegen zirkulärer Imports)
- `F541` unnötige f-strings: Können mit `--fix` automatisch behoben werden
- mypy-Warnungen in Backends: OpenAI SDK Type-Mismatches (OpenAI-Library Issue)
- mypy `no_implicit_optional`: Bestehender Code, wird nicht refactored

---

## AIfred API - Message Injection

Eine Nachricht als eigene Eingabe des Users in eine Sitzung geben (z. B. für Tests); der Server
führt den Zug aus wie eine im Chat geschriebene Nachricht, auch ohne offenen Tab:

```bash
# API Endpoint: POST http://localhost:8002/api/chat/inject
# Parameter: sender (Pflicht, nur Anzeige), session_id, message, token
# Auth: token MUSS gesetzt sein (INJECT_API_TOKEN aus .env) — sonst 403/503

curl -s "http://localhost:8002/api/chat/inject" \
  -X POST \
  -H "Content-Type: application/json" \
  -d '{"sender": "Claude", "session_id": "SESSION_ID_HIER", "message": "Deine Nachricht hier", "token": "<INJECT_API_TOKEN>"}'

# Erfolgreiche Antwort (queued=true: wartet hinter dem laufenden Zug der Sitzung):
# {"success":true,"message":"Turn started","session_id":"...","queued":false}
```

**Session-ID finden:** `ls -t data/sessions/` (neueste `.json`), oder `GET /api/sessions`
mit Login-Cookie.

**Wichtig:**
- Port ist `8002` (der Server, `aifred/server.py`)
- `session_id` ist der Dateiname unter `data/sessions/<session_id>.json`; eine unbekannte
  Sitzung gibt `404`. Läuft in der Sitzung schon ein Zug, wartet die Nachricht in der
  Warteschlange `pending_messages` und startet, wenn er endet (derselbe Weg wie eine
  Chat-Nachricht oder ein Diktat, `turn_service.submit_turn`). Arbeitet ein Agent gerade mit
  Werkzeugen, nimmt er sie schon zwischen zwei Werkzeugrunden auf, wenn der Schalter der Sitzung
  an ist (`interjections`, Standard an): jede Nachricht, in jedem Modus, egal wen sie nennt; ihre
  Bilder sieht sein Modell selbst, sonst beschreibt sie der Beschreiber (`turn_service.interjection_source`).
  Nicht in Zügen eines Kanals oder Auftrags (deren Antwort geht an jemand anderen, mit dessen Rechten).
  Ein Moduswechsel per Text wird dabei nicht ausgeführt
- Ob der Zug fertig ist: `GET /api/chat/status?session_id=…` (`is_generating`, Login-Cookie)
- **`token` ist Pflicht** — Wert aus `INJECT_API_TOKEN` (`.env`). Ohne gültiges
  Token antwortet der Endpoint mit `403` (falsch) bzw. `503` (nicht konfiguriert).
  Schützt den Remote-Control-Zugang zum Agenten.

---

## AIfred API - Ansagen auf den Echo Dot (ohne LLM)

`POST /api/audio/announce` (`freeecho2_channel/announce_api.py`, das `api` des Kanals) liest einen fertigen Text auf
einem FreeEcho.2-Raum vor — derselbe Zustellweg wie die proaktiven Alarme
(`announce_to_channel` → TTS des Echo-Plugins → Alarm-Warteschlange, Ansagen eines
Raums laufen nacheinander). Aufrufer ist z. B. Agent-Orc.

- Auth: `Authorization: Bearer <ANNOUNCE_API_TOKEN>` (`.env`), fail-closed (503 ohne
  Token, 403 bei falschem). Pfad ist von der Login-Cookie-Pflicht ausgenommen, weil der Kanal sein Token meldet
  (`PluginApi.service_token`). Erst das Token, dann der Schalter: ohne gültiges Token 403, auch bei abgeschaltetem
  Kanal; mit Token und Kanal aus 409.
- Body `{"room": "...", "text": "..."}` ODER `{"room": "...", "texts": ["Absatz", ...],
  "pause_ms": 1000, "speaker": "Whisper"}`; `room` = Raumname, `@gruppe` oder `*`.
  `texts` = mehrere Absätze als EINE Ansage (`pause_ms` = Stille zwischen den Absätzen); gesprochen wird mit der
  Ansagen-Stimme (Seite Audio, `tts_voices.ANNOUNCE_VOICE` je Engine in `tts_agent_voices_per_engine`; ohne eigene
  Wahl AIfreds Stimme; die Stimme gehört dem Absender: `tts_voices.Sender`, ein Agent als Absender spricht mit seiner
  Stimme, das Agenten-Werkzeug und Aufträge also mit der ihres Agenten); `speaker`
  ist PFLICHT (Name des Sprechers, etwa ein Agent von Agent-Orc, keine anonymen Ansagen, sonst 422): er steht in der Bubble-Kopfzeile, das Modell sieht „Nachricht von <speaker>“. `route` (optional) = Name einer Sprach-Weiche
  (`voice_routes.json` des Echo-Plugins): die Ansage steht dann in der Sitzung dieser Weiche im Raum statt in der des
  Raums (unbekannte Weiche: 404). Ob ein Ding vor und ein Dong nach der Ansage angefordert wird,
  ist eine Plugin-Einstellung (`FREEECHO2_NOTIFICATION_START_TONE` / `_END_TONE`, an/aus), nicht
  Sache des Aufrufers; welcher Ton das ist, legt der Puck fest (`notification_wav` / `_end_wav`).
  `GET /api/audio/announce/rooms` liefert die gerade verbundenen Räume.
- Einheit der Sprachausgabe: EINE Einstellung pro TTS-Engine, systemweit für alle Agenten und Kanäle
  (Browser: Sprachausgabe-Panel; Speicher `tts_toggles_per_engine[engine]["unit"]`; Standard je Engine = `unit_default`
  der Katalogzeile der TTS-Suite; gelesen in `lib.tts_service.entries()`, die Einheit je Eintrag): `sentence`,
  `paragraph` oder `whole` (alles am Stück, beste Qualität, die erste Sprache kommt erst nach der
  kompletten Erzeugung). Das Echo-Plugin liest sie nur, es kennt keine eigene Einstellung dafür. Der TTS-Dienst zerlegt den Text nach der Einheit des sprechenden Eintrags (`texts` = EIN Text, Absätze durch Leerzeilen;
  an jeder Absatzgrenze liefert der Dienst einen Pause-Marker `pause_ms`, aus dem AIfred Stille macht);
  der erste Abschnitt läuft los, die übrigen entstehen währenddessen (`lib/speech_synthesis.py`). Braucht ein Segment
  länger als `KEEPALIVE_SEC` des Dienstes, schickt er einen Keep-alive-Marker, aus dem AIfred 20 ms Stille macht
  (das 30-s-Inaktivitäts-Timeout des Pucks löst nie aus, er ist die einzige Erkennung einer toten
  Verbindung; die Pumpe im Orchestrator hat keine zweite Uhr). Jede Ansage wird in der Sitzung des Raums dokumentiert (`record_autonomous_turn`).
- 404 bei unbekanntem/nicht verbundenem Raum, keine Längengrenze. Chime fest `notification`, nie `alarm`; Beginn- und Ende-Ton
  spielt der Puck selbst (Protokoll v2: `audio_flag(…, start_tone)` und `audio_end(end_tone)`, Slots
  `notification_wav` / `notification_end_wav` in der Puck-Oberfläche). Läuft Musik/Hörbuch/TTS, hält der Server
  sie vor der Ansage per `_pause` am Puck an und wartet auf die Bestätigung (sonst wird die Ansage verworfen).
- Port 8002 (Backend), nicht 3002.

---

## AIfred Systemdienst

AIfred läuft als PolKit Systemdienst (NICHT als root!):

```bash
# Neustart
systemctl restart aifred-intelligence.service

# Status prüfen
systemctl status aifred-intelligence.service

# Logs ansehen
journalctl --user -u aifred-intelligence -f
```

---

## HuggingFace Model Download

**Model Discovery verwendet HuggingFace Cache:**
- Siehe `aifred/lib/model_discovery.py` → `discover_huggingface_models()`
- Scannt `~/.cache/huggingface/hub/models--*` für vLLM-kompatible Modelle
- Download-Anleitung siehe `~/.claude/CLAUDE.md` (global für alle Projekte)