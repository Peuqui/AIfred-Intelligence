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
│   │   ├── document_store.py · file_manager.py · embeddings.py   # RAG (ChromaDB, bge-m3)
│   │   ├── document_tools.py      # Tools of the documents folder (read_file, write_file, search_documents, …)
│   │   ├── horarium_tools.py      # Chat tools of the scheduled jobs (horarium_create, _list, _update, _delete)
│   │   ├── core_tool_groups.py    # The one place for the core's tool groups (images, documents, Horarium)
│   │   ├── document_sources.py    # Further document sources (protocol; plugins offer them, e.g. Google Drive)
│   │   ├── agent_memory.py        # Per-agent long-term memory
│   │   ├── message_hub.py · message_processor.py · routing_table.py · envelope.py   # Message Hub
│   │   ├── scheduler.py           # Cron / interval / one-shot jobs, also jobs with sub-tasks
│   │   ├── task_plan.py           # Task plan (frame, parts, positions, columns) and the one check
│   │   ├── plan_engine.py · plan_record.py   # Plan engine (parts as sub-agents), recording tool with read check
│   │   ├── task_run.py            # TaskSession: one task run of a sub-agent (delegation and the plan engine)
│   │   ├── security.py · credential_broker.py · auth.py · oauth/   # Tiers, secrets, login, OAuth broker
│   │   ├── calibration/           # Context calibration (llama.cpp flow, vLLM flow)
│   │   ├── vision_*.py · frame_sources/ · frame_hub.py   # Vision + Vigilantia
│   │   ├── frame.py               # Frame (one image with source and time), neutral, no camera scan on import
│   │   ├── camera_utils.py · camera_prompts.py   # Camera helpers and prompts (move into the camera plugin later)
│   │   ├── tts_client.py · tts_service.py · tts_voices.py   # Client of the TTS-Suite service: HTTP/WebSocket, catalog ↔ AIfred's list, voices
│   │   ├── tts_llm_coordination.py · tts_stress_burnin.py   # LLM profile plan, release before a load, TTS burn-in measurement
│   │   ├── gpu_orc_client.py      # Connection to GPU-Orc: clear the cards before a load, who holds which card (empty `GPU_ORC_URL` = off)
│   │   ├── gpu_orc_protocol.py    # GPU-Orc's protocol: a copy from the GPU-Orc repo (scripts/sync_clients.py), never edit here
│   │   ├── speech_synthesis.py · pcm_buffer.py · audio_*.py · audio_channels/   # Synthesis, STT, output paths (browser, local; channels report their own)
│   │   ├── api/                   # REST API (FastAPI, mounted under /api): chat, agents, audio, announce, tts, documents, vision, …
│   │   ├── i18n/                  # UI translations (de.json, en.json)
│   │   └── config.py              # Defaults and tunables
│   ├── plugins/
│   │   ├── tools/           # Tool plugins (sandbox, research, vision, google_suite, printer, subagent, …)
│   │   └── channels/        # Channel plugins (telegram, discord, email, freeecho2, ai_connect)
│   └── theme.py             # Colors (COLORS), loaded by Vue as CSS variables
├── frontend/                # Interface: Vue 3, Vite, TypeScript (build to frontend/dist)
├── prompts/{de,en}/         # All LLM-visible text — never hardcoded in code
├── data/                    # Runtime data: settings.json, sessions/, chromadb/, logs/, caches
├── docker/                  # ChromaDB + SearXNG (docker-compose.yml), tts/<service>/ (local TTS containers) + tts/voices/ (shared reference voices)
├── systemd/                 # Unit templates, rendered by scripts/install-services.sh
├── scripts/                 # Installers, llama-swap autoscan/restart, patches, maintenance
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
mypy aifred/ tests/ --python-executable venv/bin/python --ignore-missing-imports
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
