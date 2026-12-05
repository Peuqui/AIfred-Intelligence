# Überblick über die Codebasis

> **English version:** [codebase.md](../../en/architecture/codebase.md)

Wo was liegt. Den Weg einer einzelnen Anfrage beschreibt
[LLM-Call-Architektur](llm-call.md); die Code-Landkarte der Recherche steht in
[Recherche-Pipeline](research-pipeline.md#code-landkarte).

```
AIfred-Intelligence/
├── aifred/
│   ├── server.py            # Der Server (FastAPI/uvicorn): API unter /api, Vue-Oberfläche, /_upload/, /vendor/
│   ├── backends/            # LLM-Backend-Adapter (llamacpp, vllm, ollama, cloud_api) — siehe backends/README.md
│   ├── lib/                 # Kern-Bibliotheken — hier zuerst suchen
│   │   ├── turn_service.py · turn_debate.py · debate_seats.py   # Ein Zug von der Nachricht bis zur Antwort, Diskussionsmodi, Plätze
│   │   ├── llm_pipeline.py · llm_client.py   # LLM-Calls, Tool-Schleife, Streaming
│   │   ├── prompt_loader.py       # Prompt-Dateien + Schichten-Merge
│   │   ├── message_builder.py     # Message-Formatierung, Perspektive pro Agent
│   │   ├── context_manager.py     # History-Kompression
│   │   ├── intent_detector.py     # Intent, Adressat, Moduswechsel
│   │   ├── context_window.py · url_utils.py   # Kontextfenster je Agent und Modell, Identität einer Web-Adresse
│   │   ├── function_calling.py · tool_args.py · tool_output_cap.py · model_input.py · history_entries.py   # Werkzeugaufrufe: ToolKit, strenges Parsen der Argumente, Kappung der Ergebnisse am Kontextbudget, was das Modell als Eingabe sah, ein Format der History-Einträge einer Werkzeugrunde
│   │   ├── repetition_guard.py · model_gate.py · pipeline_registry.py   # erkennt wiederholte Sätze beim Streamen; Tor für die Modelle eines Zuges (gleiche Modelle nebeneinander, andere warten); der laufende Zug je Sitzung, damit ein Stopp ihn abbrechen kann
│   │   ├── model_manager.py · model_discovery.py · ollama_models.py · gguf_utils.py · operating_points.py · mode_lineups.py   # Modellsortierung, Modellsuche je Backend, GGUF-Metadaten, feste Betriebspunkte der llama-swap-Einträge, Aufstellung je Diskussionsmodus
│   │   ├── document_store.py · file_manager.py · embeddings.py   # RAG (ChromaDB, bge-m3)
│   │   ├── document_tools.py      # Dateiwerkzeuge des Dokumentenordners (read_file, write_file, search_documents, …)
│   │   ├── horarium_tools.py      # Chat-Werkzeuge der geplanten Aufgaben (horarium_create, _list, _update, _delete)
│   │   ├── core_tool_groups.py    # Die eine Verteilstelle der Werkzeuggruppen des Kerns (Bilder, Dokumente, Horarium)
│   │   ├── document_sources.py    # Weitere Dokumentenquellen (Protokoll; Plugins bieten sie an, z. B. Google Drive)
│   │   ├── document_changes.py · document_indexing.py · document_search_index.py · text_search.py · chroma_client.py   # geänderte Dateien eines Werkzeugaufrufs, Indexierung als Server-Job, erschöpfende Suche über alle Chunks, Wortsuche, die eine Stelle für ChromaDB-Clients
│   │   ├── file_areas.py · file_browser.py · file_ops.py · source_ops.py · line_window.py   # Dateiauswahl der Oberfläche: Bereiche, Ordner und Dateien, Aktionen je Bereich (Ordner, Dokumentenquelle), Zeilenbereich einer Datei
│   │   ├── address_books.py   # Adressbücher des Besitzers (Protokoll; Plugins bieten sie an)
│   │   ├── groupware.py       # Termine, Kontakte, Aufgaben des Besitzers auf einem Server (Protokoll; ein Plugin bietet ihn an)
│   │   ├── upload_files.py · vendor_files.py · authenticated_static.py · page_files.py · atomic_write.py   # Dateien unter /_upload/ und /vendor/, Auslieferung mit Login-Cookie, eine Seite mit ihren Nachbardateien unter /_page/, die eine Art, eine Datei atomar zu schreiben
│   │   ├── agent_memory.py        # Langzeitgedächtnis pro Agent
│   │   ├── agent_config.py · agent_settings.py · agent_tuning.py · agent_choices.py · agent_bundle.py   # Agent-Definitionen (data/agents.json), Tuning je Agent, Schnellauswahl (Modell, Persona, Denken), Export/Import eines Agent-Pakets
│   │   ├── settings.py · runtime_settings.py · types.py   # settings.json speichern, was ein Zug aus den Einstellungen liest samt Regeln, zentrale Typen
│   │   ├── session_storage.py · session_events.py · session_title.py · session_trash.py · session_memory.py · read_mark.py   # Sitzungen: Speicher, Ereignisstrom, Titel, Papierkorb, „Merken“ ins Langzeitgedächtnis, Lesemarke
│   │   ├── browser_push.py · browser_reading.py · reply_speech.py · turn_images.py · image_model.py   # was der Server an die offenen Tabs schickt: Sprachausgabe im Browser, gesprochene Antwort, Bilder eines Zuges, Bildmodell der Maschine
│   │   ├── chat_output.py · bubble.py · chat_export.py · standalone_page.py · markdown_render.py · html_tags.py · formatting.py   # Ausgabeordner einer Sitzung (data/chat_output/), Blasen-Artefakte, Chat-Export als eine HTML-Datei, Seiten als Einzeldatei, Markdown für Kanäle, Tag-Sperrliste, Textformatierung
│   │   ├── message_hub.py · message_processor.py · routing_table.py · envelope.py   # Message Hub
│   │   ├── scheduler.py           # Cron-/Intervall-/Einmal-Jobs, auch Jobs mit Teilaufträgen
│   │   ├── cron.py · job_notes.py · alert_bus.py   # Cron-Ausdrücke des Horariums, Notizen („Akte“) und Datenordner eines Jobs, Alarm-Pipeline (Erzeuger und Kanäle getrennt)
│   │   ├── task_plan.py           # Aufgabenplan (Rahmen, Teile, Positionen, Spalten) und die eine Prüfung
│   │   ├── plan_engine.py · plan_record.py   # Plan-Engine (Teile als Sub-Agenten), Eintragswerkzeug mit Abrufprüfung
│   │   ├── task_run.py            # TaskSession: ein Teilauftrag eines Sub-Agenten (Delegieren und Plan-Engine)
│   │   ├── security.py · credential_broker.py · auth.py · oauth/   # Tiers, Secrets, Login, OAuth-Broker
│   │   ├── user_error.py · name_matching.py · reference_lookup.py · text_chunking.py · lxml_thread.py   # Meldung an den User in seiner Sprache; Hilfen für Plugins: Namen aus der Spracherkennung, Stellenangaben, Textteile für Übersetzung, libxml2 in einem Thread
│   │   ├── plugin_base.py · plugin_registry.py · plugin_modules.py · plugin_admin.py · plugin_background.py   # Plugin-System: Basisklassen, Registry (findet Kanäle und Tools in Unterordnern), Zugriffsstufen je Modul, Verwaltung in den Einstellungen, Hintergrundarbeit nur solange das Plugin an ist
│   │   ├── calibration/           # Kontext-Kalibrierung (llama.cpp-Ablauf, vLLM-Ablauf)
│   │   ├── calibration_gate.py · perf_metrics.py   # Gate „GPUs gehören der Kalibrierung“, Leistungskennzahlen
│   │   ├── gpu_detection.py · gpu_utils.py · nvidia_smi.py · process_utils.py   # GPU-Erkennung und Backend-Verträglichkeit, freier VRAM/RAM, nvidia-smi-Abfrage, Prozessverwaltung der Backends
│   │   ├── model_vram_cache.py · vlm_vram_cache.py · mmproj_encode_vram_cache.py · sidechannel_vram_cache.py · vram_peak_cache.py · vlm_naming.py · vlm_stress_prewarm.py   # VRAM-Zwischenspeicher (Modelle, Vision, mmproj, Nebenkanal, gemeinsamer Kern), Namen der Describer-Profile, Stress-Vorwärmen
│   │   ├── vision_*.py · image_describe.py · describer_list.py · remote_describers.py   # Bildbeschreibung: wer beschreibt (Routing, Reihenfolge der Describer, Describer auf anderen Rechnern), Analyzer, GPU-Wahl, VRAM-Prüfung; Kern-Werkzeug describe_image
│   │   ├── frame.py               # Frame (ein Bild mit Quelle und Zeit), neutral, ohne Quellen-Scan beim Import
│   │   ├── pdf_pages.py · video_split.py   # PDF-Seiten als Bilder (Scans), Videodatei ohne Neukodieren teilen
│   │   ├── tts_client.py · tts_service.py · tts_voices.py   # Client der TTS-Suite: HTTP/WebSocket, Katalog ↔ AIfreds Liste, Stimmen
│   │   ├── tts_llm_coordination.py · tts_stress_burnin.py   # Plan des LLM-Profils, Freigabe vor dem Laden, Burn-in-Messung der TTS
│   │   ├── gpu_orc_client.py      # Anschluss an GPU-Orc: Karten vor dem Laden freiräumen, wer welche Karte belegt (leere `GPU_ORC_URL` = aus)
│   │   ├── gpu_orc_protocol.py    # Protokoll von GPU-Orc: Kopie aus dem GPU-Orc-Repo (scripts/sync_clients.py), nie hier ändern
│   │   ├── gpu_hold.py · gpu_release.py · gpu_orc_work.py   # Hold der Karten, wie AIfreds Verbraucher ihn beachten; Freigabe-Schnittstelle der Suiten (`POST /gpu/release`); meldet GPU-Orc laufende Arbeit
│   │   ├── speech_synthesis.py · pcm_buffer.py · audio_processing.py · audio_channels/   # Sprachausgabe an Kanäle mit eigenem Lautsprecher, PCM-Puffer, Audiodateien einer Sitzung, Protokoll der Ausgabewege (Kanäle und Plugins melden ihre eigenen)
│   │   ├── dictation.py · stt_client.py · loudness.py · media_library.py · mpv_ipc.py   # Diktat und Audiodateien auf dem Server, Client der STT-Suite, Lautheitsindex, Mediathek als Angebot des Kerns, mpv-IPC
│   │   ├── tts_settings.py · tts_text_filter.py · speech_splitting/   # Einstellungen der Sprachausgabe für jede Oberfläche, was AIfred selbst aus der Sprache hält, Zerlegung in Einheiten je Engine
│   │   ├── backend_overview.py · backend_switch.py · service_status.py · service_control.py · machine.py   # Backends ohne Browser abfragen, Backend und Cloud-Anbieter wechseln, Status der Dienste, Laden/Entladen auf Klick, Rechnername
│   │   ├── server_startup.py · server_shutdown.py · loop_watchdog.py · logging_utils.py · debug_bus.py · debug_format.py   # Start und Ende des Servers, Wächter der Event-Schleife, Debug-Log und -Bus
│   │   ├── cleanup_utils.py · lookup_cache_cleanup.py · storage_manager.py · task_utils.py · timer.py   # Aufräum-Tasks (gleiche Uhrzeit, Lookup-Caches), Verwaltung ungeräumter Dateispeicher, asyncio-Tasks stoppen, Zeitmessung
│   │   ├── api/                   # REST API (FastAPI, unter /api gemountet): chat, sessions, agents, speech, tts, documents, files, describers, gpu, jobs, memory, plugins, backend, system, …; jedes Plugin bringt seine eigenen Endpunkte mit (Modul `api`)
│   │   ├── i18n/                  # UI-Übersetzungen (de.json, en.json)
│   │   └── config.py              # Defaults und Stellschrauben
│   ├── plugins/
│   │   ├── tools/           # Tool-Plugins (audio_player, bible, calculator, epim, google_suite, judaica, mcp_client, narrator, nextcloud, part_check, printer, research, sandbox, subagent, system_monitor, translator, vigilantia)
│   │   └── channels/        # Channel-Plugins (ai_connect_channel, discord_channel, email_channel, freeecho2_channel, portal_channel, telegram_channel)
│   └── theme.py             # Farben (COLORS), Vue lädt sie als CSS-Variablen
├── assets/                  # Lokale JS-Bibliotheken (assets/vendor, unter /vendor ausgeliefert), KaTeX, Logo
├── frontend/                # Oberfläche: Vue 3, Vite, TypeScript (Build nach frontend/dist)
├── prompts/{de,en}/         # Alles, was das LLM sieht — nie im Code hardcodiert
├── data/                    # Laufzeitdaten: settings.json, sessions/, chromadb/, logs/, Caches
├── docker/                  # ChromaDB (docker-compose.yml); ein Plugin bringt eigene Container in seinem Ordner mit
├── systemd/                 # Unit-Vorlagen, gerendert von scripts/install-services.sh
├── scripts/                 # Installer, llama-swap-Autoscan/-Restart, Benchmarks, Wartung, Bibliotheks-Server
├── deploy/                  # Optionale Extras (AIfred Bibliothek: Dokumenten-UI hinter nginx)
├── docs/{de,en}/            # Dokumentation (Index: docs/README.md)
└── tests/                   # pytest-Suite
```

**Konventionen**
- Plugins sind atomar: Ein Plugin importiert nie ein anderes Plugin; gemeinsame
  Logik gehört nach `aifred/lib/`. Ein Plugin abzuschalten (Markierung `.disabled`
  in seinem Ordner, der Code bleibt liegen) darf nichts kaputt machen. Plugins schreiben:
  [Plugin-Entwicklung](../guides/plugin-development.md).
- Alles, was das LLM liest, liegt in `prompts/de/` und `prompts/en/` — immer in
  beiden Sprachen.
- Zahlen für den User laufen über `format_number()` (`aifred/lib/formatting.py`)
  für locale-abhängige Formatierung.
- Fehler fängt man dort, wo sie auftreten können, und nur sie (`sqlite3.Error`, `OSError`,
  `cv2.error`, `OLLAMA_ERRORS` …). Ein breites `except Exception` steht nur an einer echten
  Grenze — eine Schleife, die weiterlaufen muss, ein Rückruf, eine Regel oder Kamera unter
  mehreren, eine Aktion mit sichtbarer Fehlermeldung — und nennt seinen Grund und schreibt den
  Traceback ins Log. `tests/test_broad_except_reasons.py` lehnt `# noqa: BLE001` ohne Grund ab.

**Qualitätsprüfungen**
```bash
ruff check aifred tests
mypy aifred/ tests/ --python-executable venv/bin/python
venv/bin/python -m pytest
```

- ruff und mypy liegen nicht im Projekt-venv; installiere sie getrennt (geprüft mit ruff 0.16 und
  mypy 2.4). Die Typen des Projekts und die Stubs aus `requirements.txt` bekommt mypy über
  `--python-executable`. Geprüft wird `aifred/` und `tests/` ohne Ausnahme für eigenen Code.
- Meldet mypy „Module not callable“, ohne Cache gegenprüfen (`--no-incremental`).
- Einige Tests brauchen Dateien, die nur auf einem eingerichteten Rechner liegen:
  `data/vllm_runtime.yaml` (vLLM-Kalibrierung), `data/epim/test-fixture.epim` und
  `lib/firebird25/` (EPIM-Datenbank). Fehlen sie, überspringen sich die EPIM-Tests, die
  Kalibrier-Tests schlagen fehl.
