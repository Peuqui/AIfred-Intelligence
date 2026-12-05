# Codebase Overview

> **Deutsche Version:** [codebase.md](../../de/architecture/codebase.md)

Where things live. For the path of a single request see
[LLM Call Architecture](llm-call.md); for the research code map see
[Research Pipeline](research-pipeline.md#code-map).

```
AIfred-Intelligence/
├── aifred/
│   ├── server.py            # The server (FastAPI/uvicorn): API under /api, Vue interface, /_upload/, /vendor/
│   ├── backends/            # LLM backend adapters (llamacpp, vllm, ollama, cloud_api) — see backends/README.md
│   ├── lib/                 # Core libraries — search here first
│   │   ├── turn_service.py · turn_debate.py · debate_seats.py   # One turn from message to answer, discussion modes, seats
│   │   ├── llm_pipeline.py · llm_client.py   # LLM calls, tool loop, streaming
│   │   ├── prompt_loader.py       # Prompt files + layer merge
│   │   ├── message_builder.py     # Message formatting, per-agent perspective
│   │   ├── context_manager.py     # History compression
│   │   ├── intent_detector.py     # Intent, addressee, mode switch
│   │   ├── context_window.py · url_utils.py   # Context window per agent and model, identity of a web address
│   │   ├── function_calling.py · tool_args.py · tool_output_cap.py · model_input.py · history_entries.py   # Tool calls: ToolKit, strict parsing of arguments, capping results against the context budget, what the model was given as input, one format for the history entries of a tool round
│   │   ├── repetition_guard.py · model_gate.py · pipeline_registry.py   # detects repeated sentences while streaming; gate for a turn's models (same models side by side, others wait); the running turn per session, so a stop can cancel it
│   │   ├── model_manager.py · model_discovery.py · ollama_models.py · gguf_utils.py · operating_points.py · mode_lineups.py   # model sorting, model discovery per backend, GGUF metadata, static operating points of llama-swap entries, line-up per discussion mode
│   │   ├── document_store.py · file_manager.py · embeddings.py   # RAG (ChromaDB, bge-m3)
│   │   ├── document_tools.py      # Tools of the documents folder (read_file, write_file, search_documents, …)
│   │   ├── horarium_tools.py      # Chat tools of the scheduled jobs (horarium_create, _list, _update, _delete)
│   │   ├── core_tool_groups.py    # The one place for the core's tool groups (images, documents, Horarium)
│   │   ├── document_sources.py    # Further document sources (protocol; plugins offer them, e.g. Google Drive)
│   │   ├── document_changes.py · document_indexing.py · document_search_index.py · text_search.py · chroma_client.py   # files a tool call changed, indexing as a server job, exhaustive search over every chunk, word search, the one place for ChromaDB clients
│   │   ├── file_areas.py · file_browser.py · file_ops.py · source_ops.py · line_window.py   # the interface's file requester: areas, folders and files, actions per area (folder, document source), a range of lines from a file
│   │   ├── address_books.py   # Address books of the owner (protocol; plugins offer them)
│   │   ├── groupware.py       # The owner's appointments, contacts and tasks on a server (protocol; a plugin offers it)
│   │   ├── upload_files.py · vendor_files.py · authenticated_static.py · page_files.py · atomic_write.py   # files under /_upload/ and /vendor/, serving with the login cookie, a page and the files next to it under /_page/, the one way to write a file atomically
│   │   ├── agent_memory.py        # Per-agent long-term memory
│   │   ├── agent_config.py · agent_settings.py · agent_tuning.py · agent_choices.py · agent_bundle.py   # Agent definitions (data/agents.json), tuning per agent, quick choices (model, persona, thinking), export/import of an agent bundle
│   │   ├── settings.py · runtime_settings.py · types.py   # settings.json persistence, what a turn reads from the settings with the rules, central types
│   │   ├── session_storage.py · session_events.py · session_title.py · session_trash.py · session_memory.py · read_mark.py   # Sessions: storage, event stream, title, trash, "remember" into the long-term memory, read mark
│   │   ├── browser_push.py · browser_reading.py · reply_speech.py · turn_images.py · image_model.py   # what the server pushes to the open tabs: speech output in the browser, the spoken reply, images of a turn, the machine's image model
│   │   ├── chat_output.py · bubble.py · chat_export.py · standalone_page.py · markdown_render.py · html_tags.py · formatting.py   # a session's output folder (data/chat_output/), bubble artifacts, chat export as one HTML file, pages as standalone files, Markdown for channels, tag blacklist, text formatting
│   │   ├── message_hub.py · message_processor.py · routing_table.py · envelope.py   # Message Hub
│   │   ├── scheduler.py           # Cron / interval / one-shot jobs, also jobs with sub-tasks
│   │   ├── cron.py · job_notes.py · alert_bus.py   # cron expressions of the Horarium, a job's notes ("Akte") and data folder, alert pipeline (producers and channels kept apart)
│   │   ├── task_plan.py           # Task plan (frame, parts, positions, columns) and the one check
│   │   ├── plan_engine.py · plan_record.py   # Plan engine (parts as sub-agents), recording tool with read check
│   │   ├── task_run.py            # TaskSession: one task run of a sub-agent (delegation and the plan engine)
│   │   ├── security.py · credential_broker.py · auth.py · oauth/   # Tiers, secrets, login, OAuth broker
│   │   ├── user_error.py · name_matching.py · reference_lookup.py · text_chunking.py · lxml_thread.py   # message to the user in their language; helpers for plugins: names from speech recognition, passage references, text chunks for translation, libxml2 in one thread
│   │   ├── plugin_base.py · plugin_registry.py · plugin_modules.py · plugin_admin.py · plugin_background.py   # Plugin system: base classes, registry (finds channels and tools in sub-folders), access levels per module, management in the settings, background work only while the plugin is on
│   │   ├── calibration/           # Context calibration (llama.cpp flow, vLLM flow)
│   │   ├── calibration_gate.py · perf_metrics.py   # gate "the GPUs belong to the calibration", performance figures
│   │   ├── gpu_detection.py · gpu_utils.py · nvidia_smi.py · process_utils.py   # GPU detection and backend compatibility, free VRAM/RAM, nvidia-smi query, process management of the backends
│   │   ├── model_vram_cache.py · vlm_vram_cache.py · mmproj_encode_vram_cache.py · sidechannel_vram_cache.py · vram_peak_cache.py · vlm_naming.py · vlm_stress_prewarm.py   # VRAM caches (models, vision, mmproj, side channel, shared core), names of describer profiles, stress prewarm
│   │   ├── vision_*.py · image_describe.py · describer_list.py · remote_describers.py   # Image description: who describes (routing, order of the describers, describers on other machines), analyzer, GPU choice, VRAM check; the core tool describe_image
│   │   ├── frame.py               # Frame (one image with source and time), neutral, no source scan on import
│   │   ├── pdf_pages.py · video_split.py   # PDF pages as images (scans), split a video file without re-encoding
│   │   ├── tts_client.py · tts_service.py · tts_voices.py   # Client of the TTS-Suite service: HTTP/WebSocket, catalog ↔ AIfred's list, voices
│   │   ├── tts_llm_coordination.py · tts_stress_burnin.py   # LLM profile plan, release before a load, TTS burn-in measurement
│   │   ├── gpu_orc_client.py      # Connection to GPU-Orc: clear the cards before a load, who holds which card (empty `GPU_ORC_URL` = off)
│   │   ├── gpu_orc_protocol.py    # GPU-Orc's protocol: a copy from the GPU-Orc repo (scripts/sync_clients.py), never edit here
│   │   ├── gpu_hold.py · gpu_release.py · gpu_orc_work.py   # the hold of the cards as AIfred's consumers respect it; the suites' release API (`POST /gpu/release`); tells GPU-Orc about running work
│   │   ├── speech_synthesis.py · pcm_buffer.py · audio_processing.py · audio_channels/   # Speech output for channels with their own speaker, PCM buffer, a session's audio files, protocol of the output paths (channels and plugins report their own)
│   │   ├── dictation.py · stt_client.py · loudness.py · media_library.py · mpv_ipc.py   # dictation and audio files on the server, client of the STT-Suite, loudness index, the media library as the core offers it, mpv IPC
│   │   ├── tts_settings.py · tts_text_filter.py · speech_splitting/   # settings of the spoken output for every interface, what AIfred itself keeps out of the speech, cutting text into units per engine
│   │   ├── backend_overview.py · backend_switch.py · service_status.py · service_control.py · machine.py   # query backends without a browser, switch backend and cloud provider, status of the services, load/unload on a click, machine name
│   │   ├── server_startup.py · server_shutdown.py · loop_watchdog.py · logging_utils.py · debug_bus.py · debug_format.py   # start and end of the server, watchdog of the event loop, debug log and bus
│   │   ├── cleanup_utils.py · lookup_cache_cleanup.py · storage_manager.py · task_utils.py · timer.py   # cleanup tasks (same time of day, lookup caches), management of uncleaned file stores, stopping asyncio tasks, duration measurement
│   │   ├── api/                   # REST API (FastAPI, mounted under /api): chat, sessions, agents, speech, tts, documents, files, describers, gpu, jobs, memory, plugins, backend, system, …; each plugin brings its own endpoints (module `api`)
│   │   ├── i18n/                  # UI translations (de.json, en.json)
│   │   └── config.py              # Defaults and tunables
│   ├── plugins/
│   │   ├── tools/           # Tool plugins (audio_player, bible, calculator, epim, google_suite, judaica, mcp_client, narrator, nextcloud, part_check, printer, research, sandbox, subagent, system_monitor, translator, vigilantia)
│   │   └── channels/        # Channel plugins (ai_connect_channel, discord_channel, email_channel, freeecho2_channel, portal_channel, telegram_channel)
│   └── theme.py             # Colors (COLORS), loaded by Vue as CSS variables
├── assets/                  # Local JS libraries (assets/vendor, served under /vendor), KaTeX, logo
├── frontend/                # Interface: Vue 3, Vite, TypeScript (build to frontend/dist)
├── prompts/{de,en}/         # All LLM-visible text — never hardcoded in code
├── data/                    # Runtime data: settings.json, sessions/, chromadb/, logs/, caches
├── docker/                  # ChromaDB (docker-compose.yml); a plugin brings containers of its own in its folder
├── systemd/                 # Unit templates, rendered by scripts/install-services.sh
├── scripts/                 # Installers, llama-swap autoscan/restart, benchmarks, maintenance, library server
├── deploy/                  # Optional extras (AIfred Bibliothek: document UI behind nginx)
├── docs/{de,en}/            # Documentation (index: docs/README.md)
└── tests/                   # pytest suite
```

**Conventions**
- Plugins are atomic: a plugin never imports another plugin; shared logic goes
  into `aifred/lib/`. Switching a plugin off (a `.disabled` marker in its folder;
  the code stays where it is) must not break anything. Writing plugins: [Plugin Development](../guides/plugin-development.md).
- Everything the LLM reads lives in `prompts/de/` and `prompts/en/` — both
  languages, always.
- User-facing numbers go through `format_number()` (`aifred/lib/formatting.py`)
  for locale-aware formatting.
- Catch errors where they can occur, and only those (`sqlite3.Error`, `OSError`, `cv2.error`,
  `OLLAMA_ERRORS` …). A broad `except Exception` stands only at a real boundary — a loop that
  must go on, a callback, one rule or camera among several, an action with a visible error
  message — and names its reason and logs the traceback. `tests/test_broad_except_reasons.py`
  rejects `# noqa: BLE001` without a reason.

**Quality checks**
```bash
ruff check aifred tests
mypy aifred/ tests/ --python-executable venv/bin/python
venv/bin/python -m pytest
```

- ruff and mypy are not in the project venv; install them separately (checked with ruff 0.16 and
  mypy 2.4). mypy gets the project's types and the stubs from `requirements.txt` through
  `--python-executable`. It checks `aifred/` and `tests/` with no exceptions for our own code.
- If mypy reports "Module not callable", re-check without the cache
  (`--no-incremental`).
- Some tests need files that exist only on a set-up machine: `data/vllm_runtime.yaml` (vLLM
  calibration), `data/epim/test-fixture.epim` and `lib/firebird25/` (EPIM database). Without
  them the EPIM tests skip themselves and the calibration tests fail.
