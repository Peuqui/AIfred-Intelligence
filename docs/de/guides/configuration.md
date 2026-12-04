# Konfiguration & Betrieb

> **English version:** [configuration.md](../../en/guides/configuration.md)

Backends, Einstellungen, Sprachausgabe (TTS-Suite), Reasoning, History-Kompression,
der Vector Store, Umgebungsvariablen und Plugin-Einstellungen, die wichtigsten
Stellschrauben in `config.py`, Performance-Tuning und was Mehrbenutzerbetrieb bedeutet.
Installation und Dienste: [Einrichtungsanleitung](deployment.md).

---

## Backends

Umschaltbar in den UI-Einstellungen:

| Backend | Modelle | Hinweise |
|---|---|---|
| **llama.cpp** über llama-swap | GGUF | Beste Rohleistung und volle GPU-Kontrolle; dreistufiger Aufbau **llama-swap** (Go-Proxy, Modellverwaltung) → **llama-server** → **llama.cpp**. Autoscan + Kalibrierung, siehe [llama.cpp-Setup](llamacpp-setup.md) |
| **vLLM** | safetensors-Checkpoints (z. B. NVFP4, MXFP4, FP8) | Läuft als `-vllm`-Einträge **unter llama-swap**, gleiche URL und gleicher Katalog wie llama.cpp; eigene Kalibrierung, siehe [vLLM-Kalibrierung](../architecture/calibration-vllm.md) |
| **Ollama** | GGUF | Einfachstes Setup, automatische Modellverwaltung |
| **Cloud-APIs** | Provider-Modelle | Claude (Anthropic), Qwen (DashScope), DeepSeek, Kimi (Moonshot) — OpenAI-kompatibel |

**Cloud-APIs** brauchen nur den Key in `.env` (`ANTHROPIC_API_KEY`,
`DASHSCOPE_API_KEY`, `DEEPSEEK_API_KEY`, `MOONSHOT_API_KEY`). Der DashScope-Key
bedient auch die Cloud-TTS-Engine Qwen-Audio 3 (siehe [Sprachausgabe](#sprachausgabe-tts)). Die Modelllisten werden
live vom `/models`-Endpoint des Providers geholt; jeder Provider merkt sich sein
zuletzt genutztes Modell; `-vl`-Varianten bleiben aus dem Dropdown für das Haupt-LLM draußen; der Token-Verbrauch
erscheint in der Debug-Konsole. Praktisch, um große Modelle ohne Hardware auszuprobieren,
für Laptops ohne GPU oder um Cloud- und lokale Qualität zu vergleichen. Bei der History-Kompression
fasst das Modell zusammen, das gerade läuft oder als Nächstes spricht (siehe unten).

**GPU-Kompatibilität:** Beim Start liest AIfred die Compute Capability jeder GPU
und warnt, wenn ein Backend nur einen Teil der Karten oder gar keine nutzen kann
(`aifred/lib/gpu_detection.py`).

---

## Einstellungen

Globale Einstellungen liegen in `data/settings.json` und werden von der UI, der REST API
(`PATCH /api/settings`, Modelle und Schalter der Agenten über `PATCH /api/agents/{id}/choices`) und
dem Message Hub gleichermaßen geschrieben.

- **`backend_models`** ist die Single Source of Truth für jede Modellrolle, pro
  Backend — beim Wechsel des Backends werden dessen Modelle wiederhergestellt:

  ```json
  {
    "backend_type": "llamacpp",
    "backend_models": {
      "llamacpp": {
        "aifred": "<model id>",
        "automatik": "<model id>",
        "vision": "<model id>",
        "sokrates": "",
        "salomo": ""
      },
      "ollama": { "aifred": "qwen3.5:4b", "vision": "qwen3.5:4b" }
    },
    "agent_tuning": {
      "aifred": { "temperature": 0.7, "reasoning": true, "thinking_by_model": { "<Basis-Id>": "high" } }
    }
  }
  ```

  Eine leere Rolle fällt auf AIfreds Modell zurück. Jeder Agent (auch eigene) hat
  seinen eigenen Eintrag.
- **`agent_tuning`** enthält pro Agent Sampling, Temperatur, Reasoning, Persönlichkeit und die
  Schalter für Speed-Varianten, dazu `thinking_by_model`: die Denkwahl des Agenten je Modell
  (`off`, `on` oder eine Stufe). Ein Modell ohne Eintrag denkt nach `toggles.thinking` des
  Agenten in `agents.json`.
- Beim ersten Start werden die Standardwerte aus `aifred/lib/config.py`
  (`BACKEND_DEFAULT_MODELS`) verwendet.
- Einstellungen pro Session (Agent, Diskussionsmodus) liegen **nicht** hier,
  sondern in der Session-Datei — siehe [REST API → Global vs. pro Session](rest-api.md#global-vs-pro-session).

- **`tts_escalation`** (und `tts_toggles_per_engine`, `tts_agent_voices_per_engine`) enthalten die Sprachausgabe, siehe unten.

**Persistenz der Sampling-Parameter**

| Parameter | Bei Neustart | Bei Modellwechsel |
|---|---|---|
| Temperatur | bleibt erhalten | auf YAML zurückgesetzt |
| Top-K, Top-P, Min-P, Repeat Penalty | auf YAML zurückgesetzt | auf YAML zurückgesetzt |

Maßgeblich für die Sampling-Standardwerte sind die Flags `--temp`, `--top-k`,
`--top-p`, `--min-p` und `--repeat-penalty` im Eintrag des Modells in
`~/.config/llama-swap/config.yaml`.

---

## Sprachausgabe (TTS)

Sprache erzeugt die **TTS-Suite**, ein eigener Dienst ([Peuqui/TTS-Suite](https://github.com/Peuqui/TTS-Suite),
Standard `127.0.0.1:5090`, Systemeinheit `tts-suite@<Benutzer>`). AIfred hält nur seine eigene
**Liste** und schickt sie mit jeder Lesung mit; der Dienst entscheidet, welcher Eintrag spricht,
startet die Container bei Bedarf und sagt einen Stimmwechsel an. Die Liste bearbeitest du im
**TTS-Tab des Agent-Editors** (Reihenfolge, An/Aus, Status je Eintrag, Sprecheinheit); Sprachausgabe
ein/aus und Autoplay stehen auf der Hauptseite.

- **Eintrag** = Engine plus Ort: `{"engine": "<key>", "host": null | "<Host-Name>", "enabled": true}`
  in `tts_escalation` (`data/settings.json`). `host: null` heißt dieser Rechner (bei Cloud-Engines
  die Cloud). Welche Engines und Hosts es gibt, steht im Katalog des Dienstes; AIfred liest und
  schaltet die Liste, er fügt nichts hinzu und entfernt nichts. Hosts (weitere Rechner mit Engines)
  gehören zur Konfiguration des Dienstes (`~/.config/tts-suite/config.json`); `tts_hosts` in der
  `settings.json` ist hinfällig.
- **Frische Installation:** Qwen3-TTS lokal → XTTS lokal → Qwen-Audio 3 → Piper → Edge → Browser.
- **Stimme, Tempo, Tonhöhe** gelten je Agent und Engine (`tts_agent_voices_per_engine`; Vorgaben aus
  `agents.json`).
- **Ansagen von außen** (`POST /api/audio/announce`) haben eine eigene Stimme je Engine, in der Stimmentabelle
  der Seite *Audio* als Zeile *Ansagen* (nur bei eingeschaltetem Echo-Channel; gespeichert unter
  `announce-voice` in `tts_agent_voices_per_engine`). Ohne eigene Wahl (Standard, „wie AIfred“) spricht AIfreds
  Stimme auf dieser Engine. Die Stimme gehört dem Absender: Die Zeile *Ansagen* spricht, wenn in der Sprechblase kein
  Agent als Absender steht (Ansage-Schnittstelle, Durchsagen und ihre Rückmeldungen, Meldungen von Kamera und
  System); Ansagen eines Agenten (`freeecho2_announce`) und eines Auftrags sprechen mit der Stimme ihres Agenten.
- **Sprecheinheit** — `sentence`, `paragraph` oder `whole` — ist eine Einstellung je Engine, gültig
  für alle Agenten und Kanäle (`tts_toggles_per_engine`).
- **VRAM:** Das kalibrierte Profil `<Modell>-tts-<Engine>` lässt Platz für die Engine; vor dem
  Kaltstart eines Modells räumt [GPU-Orc](deployment.md#9c-karten-freiräumen-gpu-orc) dessen Karten
  frei, lokale TTS-Engines eingeschlossen.
- **Dienst nicht erreichbar:** TTS-Wege scheitern laut (die Browser-Stimme übernimmt, wenn
  eingeschaltet); der Rest von AIfred läuft weiter.

Details: [TTS-Suite, Liste, Einheit, Ansagen](../architecture/tts-suite.md),
[Audio-Pipeline](../architecture/audio-pipeline.md).

---

## Spracheingabe (STT)

Die Spracherkennung macht die **STT-Suite** (eigener Container, Port 5080, Einzelheiten:
[Installation](deployment.md#9b-spracherkennung-stt-suite)). AIfred stellt nur das **bevorzugte
Gerät** ein, im **STT-Tab des Agent-Editors**: *Automatik* (Vorgabe), *Nur CPU* oder *Nur GPU*. Es
geht als `device=auto|cpu|cuda` an den Dienst und ist für Browser, Echo Dot und Dateien gleich.
Engine, Modell und Genauigkeit je Gerät, die Reihenfolge der Automatik und der Speicherpuffer stehen
auf der Oberfläche der STT-Suite (`/stt-suite/ui/` am Proxy).

**Diktat im Browser** (Knopf *Aufnahme*): Der Schalter **Diktat erst ins Eingabefeld (zum Bearbeiten)**
auf der Seite *Audio* (Abschnitt *Spracheingabe*, `show_transcription` in `settings.json`) entscheidet,
wohin der erkannte Text geht.

- **An:** Der Text landet im Eingabefeld (an vorhandenen Text angehängt); du korrigierst ihn und
  schickst ihn selbst ab.
- **Aus:** Der Text geht ohne Umweg an die KI: Der Server startet den Zug selbst (`lib/dictation.py`,
  derselbe Weg wie eine geschriebene Nachricht). Ist der Text erkannt, geht nichts mehr verloren: Der
  Zug läuft zu Ende und wird gespeichert, auch wenn du danach den Tab schließt oder das Handy sperrst.
  Diktierst du, während AIfred noch antwortet, wartet das Diktat in der Warteschlange der Sitzung und
  geht danach der Reihe nach raus; arbeitet der Agent gerade mit Werkzeugen, nimmt er es schon
  zwischen zwei Werkzeugrunden auf, wenn der Schalter unter dem Eingabefeld (Sprechblase mit Plus)
  an ist. Reißt die Verbindung schon während des Hochladens ab, ist die Aufnahme verloren.
- Erkennt AIfred im Text eine Mailadresse oder einen Link, landet er immer im Eingabefeld, weil die
  Spracherkennung so etwas oft falsch schreibt.

Der Schalter gilt für alle Sitzungen (`show_transcription` in `settings.json`).

## Reasoning und Thinking

Zwei voneinander unabhängige Schalter pro Agent in den LLM-Einstellungen:

| Schalter | Wirkung |
|---|---|
| 💭 **Reasoning** | Fügt die Chain-of-Thought-Anweisungen ein (Prompt-Schicht 2) — funktioniert mit jedem Modell, Instruct-Modelle profitieren am meisten |
| 🧠 **Thinking** | Schickt `enable_thinking` an Thinking-fähige Modelle (Qwen3, QwQ, NemoTron, …), damit sie `<think>`-Blöcke erzeugen |

- **Reasoning Effort:** Für Modelle, deren Chat-Template Stufen kennt
  (z. B. `low` … `xhigh`), wählt ein Selektor pro Agent eine aus; leer bedeutet den
  Standard des Templates, der im Label angezeigt wird.
- **Nur was das Modell kann:** Das 🧠-Menü zeigt „Aus“ nur, wo die Vorlage des Modells das
  Denken abschalten kann (GLM-5.3 denkt immer), und bei einem Modell ohne Denkphase (Qwen3-VL
  Instruct) nur „Aus“. Gelesen wird das aus der Vorlage, nicht aus dem Modellnamen.
- **Je Modell:** Die Wahl wird je Agentenzeile und Modell gespeichert. Wechselt eine Zeile auf
  ein anderes Modell, kommt die Wahl zurück, die sie zuletzt auf diesem Modell hatte; ein Modell,
  auf dem sie noch nie lief, beginnt mit der Grundeinstellung des Agenten aus `agents.json`.
  Dasselbe Modell kann in zwei Zeilen verschieden denken — etwa GLM als Hauptmodell mit einer
  Stufe für den Chat und GLM in der Vision-Zeile mit einer anderen für Bildbeschreibungen.
- **Bildbeschreibungen** (Kamera, `describe_image`, `vigilantia_analyze`, Ereignisauswertung, die Beschreibung im
  Symposion) sind Aufgabe des Vision-Agenten: Sie denken, wie die Vision-Zeile es für das
  beschreibende Modell sagt — ob das das Vision-LLM ist, ein Beschreiber eines anderen
  Rechners oder das Hauptmodell. Ein Chat-Bild, das das Hauptmodell selbst beantwortet
  (VL Direct), folgt der Zeile des Agenten, der antwortet.
- Die Reasoning-Ausgabe erscheint als Collapsible mit Modellname und Inferenzzeit.
- Die Temperatur ist unabhängig vom Reasoning (eigener Wert je Agent in der Sampling-Tabelle).
- Das Automatik-LLM läuft immer mit ausgeschaltetem Thinking — seine Entscheidungen sind schnell und
  strukturiert.
- Tool-Ketten mit Vision: Schalte **Thinking für das Vision-LLM aus** — Reasoning-Modelle
  mit Speculative Decoding (MoE/MTP) können nach dem Thinking Tool-Calls
  verschlucken.

---

## History-Kompression

**Vor** jedem LLM-Aufruf läuft eine Prüfung. Bei 85 % Kontextauslastung werden die ältesten
Nachrichten zu einer Zusammenfassung komprimiert. Dieselben Schwellen gelten **im Zug**, in der
Werkzeugschleife (siehe unten):

| Parameter (`config.py`) | Wert | Bedeutung |
|---|---|---|
| `HISTORY_COMPRESSION_TRIGGER` | 0.85 | bei 85 % Auslastung komprimieren |
| `HISTORY_COMPRESSION_TARGET` | 0.3 | Ziel nach der Kompression (Platz für ~2 Roundtrips) |
| `HISTORY_SUMMARY_MAX_RATIO` | 0.2 | höchstens 20 % des Kontexts für Zusammenfassungen |
| `TOOL_LOOP_KEPT_ROUNDS` | 2 | Werkzeugrunden des laufenden Zuges, die die Kompression im Zug nie anfasst |

**Algorithmus**
1. Vorab-Prüfung vor jedem LLM-Aufruf, Trigger bei 85 %
2. Maximale Anzahl an Zusammenfassungen aus der Kontextgröße (20 % Budget / 500 Tokens, gedeckelt bei 10)
3. Zu viele Zusammenfassungen → die älteste fliegt zuerst raus (FIFO)
4. Die ältesten Nachrichten sammeln, bis weniger als 30 % übrig sind
5. Diese zu einer Zusammenfassung komprimieren, in einer eigenen Anfrage ohne Längenvorgabe: das Modell schreibt so viel, wie der Inhalt braucht (gestreamt, der Timeout gilt zwischen zwei Stücken; fester Aufbau mit Abschnitten, Prompt `utility/history_summarization`)
6. Neue History = [Zusammenfassungen] + [verbleibende Nachrichten]

| Kontext | Trigger | Ziel |
|---|---|---|
| 7K | 5.950 tok | 2.100 tok |
| 40K | 34.000 tok | 12.000 tok |
| 200K | 170.000 tok | 60.000 tok |

Die Token-Schätzung ignoriert `<details>`-, `<span>`- und `<think>`-Blöcke (sie werden
nicht ans LLM geschickt). Zusammenfassungen erscheinen im Chat inline an der Stelle, an der die Kompression
stattfand, als Collapsibles; das FIFO-Limit gilt nur für `llm_history` — die
sichtbare `chat_history` behält jede Zusammenfassung.

**Im Zug (Werkzeugschleife):** Erreicht der Kontext einer Anfrage während der Werkzeugrunden den
Trigger (gemessen wie bisher: vom Server gemeldete Füllung plus die neuen Werkzeugergebnisse), geht die Schleife
(`tool_loop._Turn._compress`) in zwei Stufen vor, wie Claude Code. Stufe 1 braucht kein Modell
(`context_manager.clear_old_tool_results`): In allen Werkzeugrunden außer den letzten zwei ersetzt sie das Ergebnis
jedes Aufrufs durch den Text, den spätere Züge davon sehen (`function_calling.history_result_text`), wo er kürzer
ist; die Aufrufe mit ihren Argumenten bleiben. Reicht das bis zum Ziel, endet die Kompression dort (Debug-Zeile
„old tool results cleared, no handover needed“). Sonst Stufe 2, die Übergabe: Das arbeitende Modell schreibt seine
Übergabe an sich selbst in DERSELBEN Anfrage. An die Nachrichten (nach Stufe 1) hängt die Schleife nur eine
Anweisung (Rolle user, Prompt `utility/handover`) an; System-Prompt, Verlauf und Werkzeugdefinitionen bleiben
unverändert, damit der Prefix-Cache des Servers greift. Die Werkzeuge gehen mit (viele Templates stellen sie ganz an
den Anfang des Prompts), aber das Modell darf keines rufen (`LLMOptions.forbid_tool_calls`: `tool_choice="none"`;
Ollama kennt das nicht, dort wird ein zurückkommender Aufruf nicht ausgeführt); Denken ist aus. Es gibt keine
Längenvorgabe und kein Abschneiden. Danach besteht die Anfrage aus System-Nachricht(en), der Übergabe als
Kontext-Nachricht und der Nutzerfrage im Wortlaut; Werkzeugrunden und früherer Verlauf entfallen, die Übergabe
nennt den Stand und was neu zu lesen ist. Die Übergabe-Runde zählt nicht als Werkzeugrunde und erscheint nicht in der
Blase. Eine leere, abgeschnittene (`finish_reason=length`) oder fehlgeschlagene Übergabe wird laut geloggt und
lässt die Nachrichten nach Stufe 1 stehen. Das Modell, das gerade läuft, übergibt (vor der Nachricht fasst das des
ersten Redners zusammen, zwischen den Rednern einer Debatte das des nächsten); ein zweites Modell wird nie geladen. Das wirkt nur auf die
Nachrichten dieser Anfrage; die gespeicherte History bleibt, vor der nächsten Nachricht greift die Kompression wie
gewohnt. Erst wenn danach noch über dem Trigger, endet die Werkzeugphase wie zuvor: keine Werkzeuge mehr, Hinweis
`utility/context_guard`, Antwort.

---

## ChromaDB: Dokumente & Agent-Memory

ChromaDB läuft in Docker (Daten in `data/chromadb/`) und enthält zwei Arten von
Collections, beide mit **bge-m3** eingebettet (mehrsprachig, 8192 Token Kontext,
1024 Dimensionen; `aifred/lib/embeddings.py`):

| Collection | Inhalt | Zugriff |
|---|---|---|
| `aifred_documents` | Indexierte Dokumente (token-genaue Chunks) | `search_documents`-Tool; Dokument-UI und die Dateiwerkzeuge des Kerns |
| `agent_memory_<agent_id>` | Langzeitgedächtnis pro Agent | Wird vor einer Antwort abgerufen: das Verzeichnis aller Einträge, vollständig die neuesten und die zur Anfrage passenden (semantische Suche über bge-m3 mit den ersten `AGENT_MEMORY_QUERY_MAX_CHARS` Zeichen der Anfrage, Standard 8.000); Memory-Tools für den Agenten |

Das Embedding-Modell wird vom Embed-Profil in llama-swap bereitgestellt oder, als zweite
Wahl, von Ollama (`ollama pull bge-m3`). Massen-Indexierung läuft im GPU-Modus, einzelne
Abfragen im CPU-Modus (keine VRAM-Konkurrenz mit dem aktiven LLM).

Ergebnisse der Web-Recherche werden **nicht** gespeichert — jede Recherche läuft frisch.

**Wartung:** Einträge im Einstellungs-Modal (Tabs Datenbank und
Memory) durchsuchen und löschen. `scripts/chromadb-vacuum.sh` gibt den durch Löschungen freigewordenen Platz an das
Betriebssystem zurück (stoppt den Container für einige Sekunden).

**Zurücksetzen** (löscht indexierte Dokumente und Erinnerungen):

```bash
cd docker
docker compose stop chromadb
sudo rm -rf ../data/chromadb/   # created by the container as root
docker compose up -d chromadb
```

Eine einzelne Collection lässt sich im Einstellungs-Modal oder über den Python-Client
löschen (`chromadb.HttpClient(host='localhost', port=8000).delete_collection(...)`).

---

## Umgebungsvariablen und Plugin-Einstellungen

Zwei Orte, je nachdem, was ein Wert ist:

- **`.env`** (Prozess-Umgebung): Geheimnisse und Stellschrauben, die beim Start
  gelesen werden. Die UI schreibt Geheimnisse dorthin. Grundausstattung:
  [Einrichtung → Umgebung](deployment.md#umgebung-env).
- **Plugin-Einstellungen** (Plugin-Manager): nicht geheime Optionen eines Plugins,
  gespeichert in der `settings.json` neben dem Plugin. Sie sind keine
  Umgebungsvariablen, auch wenn ihre Schlüssel großgeschrieben sind.

Zusätzliche `.env`-Schlüssel, die der Code liest (nur Namen und Bedeutung):

| Schlüssel | Bedeutung |
|---|---|
| `ANNOUNCE_API_TOKEN` | Bearer-Token für `POST /api/audio/announce` (ohne Token 503) |
| `ANNOUNCE_PAUSE_MS` | Standardpause zwischen Absätzen |
| `LIST_DEFAULT` | Standardmenge einer Liste oder Suche (20). Die Antwort nennt immer die Gesamtzahl, mehr lässt sich abrufen |
| `READ_MEMORY_GUARD_BYTES` | Was beim Lesen auf einmal im Arbeitsspeicher liegen darf (25 MiB): Datei, Zeile, Webseite. Was das Modell sieht, richtet sich nach seinem Kontext (`lib/tool_output_cap.py`) |
| `READ_FILE_CHUNK_THRESHOLD_KB` | Ab dieser Größe (30 KB) weist die Beschreibung von `read_file` das Modell an, in Zeilenbereichen zu lesen |
| `SANDBOX_TIMEOUT_SECONDS` | Laufzeit eines Laufs der Code-Ausführung nach der Uhr (120 s; gelesen in `config.py` des Plugins sandbox) |
| `SANDBOX_MAX_RAM_MB`, `SANDBOX_MAX_FILE_SIZE_MB`, `SANDBOX_MAX_PROCESSES` | Schutzgrenzen der Code-Ausführung (Plugin sandbox) |
| `SECURITY_MAX_TOOL_CHAIN_DEPTH`, `SECURITY_MAX_IDENTICAL_TOOL_CALLS`, `SECURITY_RATE_LIMIT_WINDOW_SEC` | Schutz vor Werkzeug-Schleifen und Überflutung |
| `AUDIO_UPLOAD_MAX_MB`, `HTML_PREVIEW_MAX_FILES`, `LOOKUP_CACHE_MAX_BYTES`, `VLLM_CALIBRATION_CACHE_MAX_GIB`, `VLLM_PRODUCTION_CACHE_MAX_GIB`, `VLLM_PRODUCTION_CACHE_MAX_AGE_DAYS` | Speicher und Platz |
| `FREEECHO2_PAUSE_ACK_TIMEOUT_SEC` | Wie lange nach dem Anhalten eines laufenden Stroms vor einer Ansage auf die Bestätigung des Pucks gewartet wird; sonst wird die Ansage verworfen |
| `TTS_CONTROL_API_TOKEN` | Bearer-Token der TTS-Start/Stopp-API für die Dienste-Steuerseite |
| `GPU_RELEASE_API_TOKEN` | Bearer-Token der GPU-Freigabe (`/api/gpu/holders`, `/api/gpu/release`): GPU-Orc beendet damit den Arbeitsprozess der Gesichtserkennung, um ihre Karte freizuräumen |
| `GPU_ORC_URL` | Adresse des GPU-Orc dieses Rechners (Standard `http://127.0.0.1:5070`). **Leer = GPU-Orc aus:** nichts wird gefragt, nichts geloggt, Modelle laden direkt, die Ampel ist grün, kein Hold wird beachtet, keine Arbeit wird gemeldet. Der Installer setzt es leer, wenn GPU-Orc nicht installiert ist |
| `GPU_ORC_HOLD_POLL_S` | Solange jemand die Karten freihält (GPU-Orc `/hold`), wartet Arbeit im Zug (Modellanfragen, Bildbeschreibungen, Embeddings auf einer Karte) vor ihrer Anfrage und fragt alle so viele Sekunden nach (Standard 10); Arbeit außerhalb eines Zuges wird abgewiesen (siehe Deployment, GPU-Orc) |
| `OUTBOUND_ATTACHMENT_MAX_BYTES` | Größte Datei, die ein Kanal-Sendetool anhängen darf |

Wichtige Plugin-Einstellungen:

| Plugin | Schlüssel | Bedeutung |
|---|---|---|
| Google Suite | `GOOGLE_DRIVE_AGENT_FOLDER` | Name des einen Drive-Ordners, in dem die Agenten arbeiten (wird angelegt, falls er fehlt). Darin lesen, schreiben, verschieben und löschen sie, außerhalb nichts; den Ordner selbst können sie weder ändern noch löschen. Die Dokumentenseite ist nicht daran gebunden |
| Google Suite | `GOOGLE_MODULE_CALENDAR`, `GOOGLE_MODULE_CONTACTS`, `GOOGLE_MODULE_TASKS`, `GOOGLE_MODULE_DRIVE` | Je Google-Dienst `off`, `read` oder `write` (setzt AIfred durch; ein neu eingeschalteter Dienst braucht einmal Neuverbinden); Drive aus nimmt es auch von der Dokumentenseite |
| FreeEcho.2 | `FREEECHO2_LANGUAGE` | Haushaltssprache: `de` oder `en` (STT-Sprache, Prompt-Sprache, Tool-Antworten) |
| FreeEcho.2 | `FREEECHO2_NOTIFICATION_START_TONE`, `FREEECHO2_NOTIFICATION_END_TONE` | Ob Ansagen den Beginn-Ton (Ding) und den Ende-Ton (Dong) anfordern; welcher Klang das ist, legt der Puck fest |
| Drucker | `PRINTER_DEFAULT` | Standarddrucker, gewählt aus dem, was CUPS auflistet (ein einziger Drucker wird automatisch genommen) |
| Drucker | `PRINTER_MAX_COPIES` | Obergrenze für `copies` in `print_file` |

---

## Weitere Stellschrauben in `config.py`

```python
# Security
SECURITY_MAX_TOOL_CHAIN_DEPTH = 100  # tool calls per request

# Default models per backend
BACKEND_DEFAULT_MODELS = {...}       # Ollama: qwen3.5:4b für jeden Agenten und für Vision
```

URLs: `LLAMACPP_URL` (Standard `http://localhost:11435/v1`, llama-swap — wird auch
von vLLM genutzt) und der Ollama-Standard `http://localhost:11434`.

Der Ollama-Client hat kein HTTP-Timeout (`httpx.Timeout(None)`), damit lange erste
Tokens bei großen Recherche-Kontexten nicht abbrechen.

**Neustart-Button** in der UI: führt `systemctl restart aifred-intelligence` aus
(braucht die [Polkit-Regel](deployment.md#polkit-regel-neustart-ohne-sudo)); der
Browser lädt nach kurzer Verzögerung neu, Sessions bleiben erhalten.

---

## Performance

### Ollama: `OLLAMA_NUM_PARALLEL=1`

Ollamas Standard von 2 parallelen Slots **verdoppelt die KV-Cache-Allokation** für einen
Slot, den ein einzelner User nie nutzt. Mit 1 passten bei einem 30B-Modell ~222K Kontext statt
~111K auf dieselben GPUs.

```bash
sudo mkdir -p /etc/systemd/system/ollama.service.d/
sudo tee /etc/systemd/system/ollama.service.d/override.conf << 'EOF'
[Service]
Environment="OLLAMA_NUM_PARALLEL=1"
EOF
sudo systemctl daemon-reload
sudo systemctl restart ollama
```

Behalte 2+ nur bei echter gleichzeitiger Last durch mehrere User. Danach neu kalibrieren.

### llama.cpp vs. Ollama

Historische Messung (Qwen3-30B-A3B Q8_0, 2× Tesla P40); der relative
Vorsprung überträgt sich auf neuere Hardware:

| Metrik | llama.cpp | Ollama | Vorteil |
|---|:---:|:---:|:---:|
| Zeit bis zum ersten Token | 1,1 s | 1,5 s | llama.cpp −27 % |
| Generierung | 39,3 tok/s | 27,4 tok/s | llama.cpp +43 % |
| Prompt Processing | 1.116 tok/s | 862 tok/s | llama.cpp +30 % |
| Intent-Erkennung | 0,8 s | 0,7 s | ähnlich |

Wähle **llama.cpp** für Geschwindigkeit, Multi-GPU-Kontrolle über Tensor-Split und große
Kontexte; **Ollama** für den schnellsten Einstieg. Empfohlene llama-server-Parameter
pro Modell: [Modellparameter](../benchmarks/model-params.md).

---

## Mehrere Benutzer

AIfred ist ein **persönlicher Assistent** — gebaut für einen User, gut geeignet für einen Haushalt
mit zwei oder drei Personen.

**Pro Benutzer:**
- Konten mit Passwort (bcrypt) und einer Registrierungs-Whitelist, verwaltet mit
  `aifred-admin` (siehe [Einrichtungsanleitung](deployment.md#benutzerverwaltung))
- Chat-Sessions gehören ihrem Besitzer (`data/sessions/`) und sind nach dem Login von
  jedem Gerät aus erreichbar
- Jeder Browser-Tab streamt seine eigenen Antworten; externe Identitäten (Telegram-ID,
  E-Mail-Adresse) werden über `data/user_mapping.json` AIfred-Benutzern zugeordnet

**Von allen geteilt:**
- Backend, Modelle und die Einstellungen in `data/settings.json` — ein Modellwechsel durch
  einen User gilt für alle
- Die GPUs: Anfragen werden nacheinander abgearbeitet

Laufende Anfragen sind sicher (ihre Parameter liegen bereits beim Backend); die
*nächste* Anfrage eines anderen Users nutzt die neuen Einstellungen. Änderungen an Agenten, Aufträgen, Sitzungen,
Gedächtnis und Plugins erreichen offene Tabs über den Ereignisstrom; die allgemeinen Einstellungen liest ein Tab beim
Anmelden und nach eigenen Änderungen, die Modell-Schnellwahl beim Öffnen. Die Änderung eines anderen Users erscheint
dort erst nach dem Neuladen der Seite bzw. dem erneuten Öffnen der Schnellwahl.

Das ist Absicht: Lokale Hardware betreibt einen Satz Modelle effizient, nicht einen
pro User. AIfred ist kein mandantenfähiger Dienst — keine Kontingente, keine Einstellungen
pro User, und jeder eingeloggte User kann globale Einstellungen ändern. Vergib Konten
nur an Menschen, denen du vertraust.

---

## Fehlerbehebung

**Dienst startet nicht**
```bash
journalctl -u aifred-intelligence -n 50
systemctl status llama-swap ollama
```

**Neustart-Button zeigt keine Wirkung** — prüfe die Polkit-Regel
(`/etc/polkit-1/rules.d/10-aifred.rules`, siehe [Einrichtungsanleitung](deployment.md#polkit-regel-neustart-ohne-sudo)).

**Modell fehlt, Skip-Liste, OOM** — siehe [Einrichtungsanleitung → Fehlerbehebung](deployment.md#12-fehlerbehebung).

**Debug-Log:** `tail -f data/logs/aifred_debug.log` (beim Dienststart neu angelegt, bei über 1 MB wird die alte Datei als `.old` zur Seite gelegt; Skripte, die die lib importieren, hängen höchstens an, mit `AIFRED_CLI_MODE` schreiben sie nichts)
