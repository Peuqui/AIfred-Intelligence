# Plugin Overview

> **Deutsche Version:** [plugins-overview.md](../../de/guides/plugins-overview.md)

AIfred uses a unified plugin system. Plugins are auto-discovered — drop a `.py` file into `plugins/tools/` or `plugins/channels/`, done.

> **Developer Guide:** [Plugin Development Guide](plugin-development.md)
> **Security:** [Security Architecture](../architecture/security.md)

---

## Tool Plugins

Tool Plugins provide tools the LLM can call autonomously during conversations.

### Scriptorium (Workspace: Files & Documents)

**File:** `plugins/tools/workspace/`

File access to the documents directory (`data/documents/`) and search across all indexed passages, by meaning and exact words.

| Tool | Description | Tier |
|------|------------|------|
| `list_files` | List files in the documents directory | READONLY |
| `read_file` | Read a file (PDFs page-by-page with `pages="1-5"`) | READONLY |
| `write_file` | Write/edit a text file (with verify) | WRITE_DATA |
| `create_folder` | Create a subfolder | WRITE_DATA |
| `copy_file` | Copy a file (server-side, binary-safe) | WRITE_DATA |
| `move_file` | Move a file/folder (index follows) | WRITE_DATA |
| `delete_file` | Delete a file (also removes it from the index) | WRITE_DATA |
| `delete_folder` | Delete an empty folder | WRITE_DATA |
| `index_document` | Index a file into the ChromaDB vector database | WRITE_DATA |
| `search_documents` | Search indexed documents by meaning and exact words | READONLY |
| `list_indexed` | List all indexed documents | READONLY |
| `chromadb_stats` | Show all ChromaDB collections with entry counts | READONLY |
| `chromadb_clear` | Clear all entries from a collection | WRITE_SYSTEM |

**Features:**
- Page-by-page PDF reading (`pages="3,7,10-12"`)
- Line-range reading for large text files (`line_start`/`line_end`)
- Path traversal protection (confined to `data/documents/`)
- Write verify: files are read back after writing and compared
- Writing restricted to text formats (.txt, .md, .csv, .json, .xml, .html)
- Central ChromaDB management (Documents, Agent Memories)

> **Details:** [Workspace Plugin](plugins/workspace.md)

---

### EPIM (Personal Database)

**File:** `plugins/tools/epim/`

Access to an [EssentialPIM](https://www.essentialpim.com/) database (Firebird 2.5, embedded) — appointments, contacts, notes, todos, password titles. Each module off, readable or writable on its own; without a writable module the file is read-only.

| Tool | Description | Tier |
|------|-------------|------|
| `epim_search` | Search entries, lists (categories, calendars, todo lists, note trees) | READONLY |
| `epim_get` | Read one entry with all details | READONLY |
| `epim_create` | Create a new entry | WRITE_DATA |
| `epim_update` | Change/move an entry | WRITE_DATA |
| `epim_delete` | Move to the EPIM trash | WRITE_SYSTEM |

**Features:**
- Short transactions, engine-enforced read-only mode, reconnect after a mirror swap
- Strict arguments and a strict field codec (refuses instead of losing data)
- Maintenance CLI (validate, rebuild, mirror from a Windows machine)

> **Details:** [EPIM Plugin](plugins/epim.md)

---

### Nextcloud (Calendars, Tasks, Contacts)

**File:** `plugins/tools/nextcloud/`

Appointments, tasks and contacts from Nextcloud via CalDAV and CardDAV. Each module off, readable or writable on its own; writing only where Nextcloud grants the configured user the write right. Independent of the EPIM plugin.

| Tool | Description | Tier |
|------|-------------|------|
| `nextcloud_search` | Appointments in a date window, tasks, contacts, notes; calendars, task lists, address books | WRITE_DATA |
| `nextcloud_get` | Read one entry with all details | WRITE_DATA |
| `nextcloud_create` | Create an appointment, task, contact or note | WRITE_DATA |
| `nextcloud_update` | Change an appointment, task, contact or note | WRITE_DATA |
| `nextcloud_delete` | Delete an appointment, task, contact or note | WRITE_SYSTEM |
| `nextcloud_file_list`, `_read` | List, search and read files in the agent folder | WRITE_DATA |
| `nextcloud_file_write`, `_move` | Write and move files in the agent folder | WRITE_DATA |
| `nextcloud_file_delete` | Put a file into the trash bin | WRITE_SYSTEM |

> **Details:** [Nextcloud Plugin](plugins/nextcloud.md)

---

### Investigatio (Web Research)

**File:** `plugins/tools/research/`

Automatic web research with multiple search APIs — every research runs fresh.

| Tool | Description | Tier |
|------|------------|------|
| `web_search` | Web search via Brave, Tavily or SearXNG | READONLY |
| `web_fetch` | Fetch and extract URL content | READONLY |

**Features:**
- Multi-API with automatic fallback
- Result scraping and ranking

> **Details:** [Research Plugin](plugins/research.md)

---

### Laboratorium (Sandbox: Code Execution)

**File:** `plugins/tools/sandbox/`

Isolated Python code execution in subprocess.

| Tool | Description | Tier |
|------|------------|------|
| `execute_code` | Run Python code (documents read-only) | WRITE_DATA |
| `execute_code_write` | Run Python code with write access to documents | WRITE_DATA |
| `render_html` | Render and check an HTML page produced by the sandbox in the headless browser | WRITE_DATA |

**Features:**
- Isolated subprocess
- Supports interactive HTML/JS visualizations
- Timeout protection
- Library list from `sandbox_libraries.json`, limited compute threads (OpenCV importable)

> **Details:** [Sandbox Plugin](plugins/sandbox.md)

---

### Sub-Agentes (Sub-Agents)

**File:** `plugins/tools/subagent/`

Main agents delegate self-contained tasks to sub-agents: a fresh model run with its own context and toolkit, only the report comes back as the tool result, the full transcript appears collapsed in the chat bubble. Settings via the gear icon: allowed tiers (default 0+2), recursion depth (default 1), sub-agent as another main agent (default off). The third setting spreads the work across several main agents: a lean main agent delegates specialist work to agents with the fitting role (identity and personality) and tools and saves up to about 45 % prefill per turn (measurement in the plugin guide). The sub-agent's results (sandbox pages with source code, screenshots, camera images, sources) appear collapsed in the bubble.

| Tool | Description | Tier |
|------|------------|------|
| `delegate_task` | Hand a sub-task with a complete handover to a sub-agent; the result is its report | READONLY |
| `run_task_plan` | Run a large task as a plan of several parts (frame, parts with positions, optional columns), one sub-agent per part with a time limit; the result is the count line "N of M positions checked" and all entries. Only in AIfred's whitelist | READONLY |

> **Details:** [Sub-Agents Plugin](plugins/subagent.md), architecture: [Sub-Agents as a Plugin](../architecture/subagent-plugin.md)

---

### Calculator

**File:** `plugins/tools/calculator/`

Mathematical calculations.

| Tool | Description | Tier |
|------|------------|------|
| `calculate` | Evaluate mathematical expressions | READONLY |

> **Details:** [Calculator Plugin](plugins/calculator.md)

---

### Auditorium (Audio Player)

**File:** `plugins/tools/audio_player/`

Audio playback on the server.

| Tool | Description | Tier |
|------|------------|------|
| `audio_play` | Play audio file (WAV, MP3, OGG, FLAC) | READONLY |
| `audio_stop` | Stop playback | READONLY |
| `audio_status` | Query playback status | READONLY |

> **Details:** [Audio Player Plugin](plugins/audio-player.md)

---

### Horarium

**File:** `plugins/tools/horarium/`

Scheduled tasks for AIfred.

| Tool | Description | Tier |
|------|------------|------|
| `horarium_create` | Create a scheduled job | WRITE_DATA |
| `horarium_list` | List all scheduled jobs | READONLY |
| `horarium_update` | Change a job | WRITE_DATA |
| `horarium_delete` | Delete a job | WRITE_DATA |

**Features:**
- Three schedule types: `cron`, `interval` (seconds), `once` (ISO timestamp)
- Delivery modes: `review`, `announce`, `webhook`
- Isolated sessions per job
- Sub-tasks: a job can carry a plan (frame, parts with positions, columns); `horarium_update` changes single parts (`part_add`, `part_update`, `part_remove`)

> **Details:** [Horarium Plugin](plugins/horarium.md)

---

### System Monitor

**File:** `plugins/tools/system_monitor/`

Hardware status: CPU, RAM, GPU, disk, temperature.

| Tool | Description | Tier |
|------|------------|------|
| `system_status` | Query hardware status (CPU, RAM, GPU, disk, temperature) | READONLY |

> **Details:** [System Monitor Plugin](plugins/system-monitor.md)

---

### Google Suite

**Directory:** `plugins/tools/google_suite/`

OAuth 2.0 integration for Google Calendar, Contacts, Tasks and Drive. Orchestrator plugin; each service off, read only, or read and write. The Tasks and Drive tools are listed in the [plugin guide](plugins/google-suite.md).

| Tool | Description | Tier |
|------|------------|------|
| `google_calendar_list_events` | List events in a time range | READONLY |
| `google_calendar_create_event` | Create a new event | WRITE_DATA |
| `google_calendar_update_event` | Update an existing event | WRITE_DATA |
| `google_calendar_delete_event` | Delete an event | WRITE_DATA |
| `google_calendar_list_calendars` | List all calendars | READONLY |
| `google_contacts_list_all` | Retrieve all contacts (paginated) | READONLY |
| `google_contacts_list_groups` | List contact groups/labels | READONLY |
| `google_contacts_list_by_group` | Retrieve contacts in a group | READONLY |
| `google_contacts_search` | Search contacts by name/email | READONLY |
| `google_contacts_create` | Create a new contact | WRITE_DATA |
| `google_contacts_update` | Update a contact | WRITE_DATA |
| `google_contacts_delete` | Delete a contact | WRITE_DATA |

**Features:**
- Single OAuth login for all services (scopes aggregated)
- Per service Off / Read / Read and write (default: all four "Read"); AIfred enforces the level itself, a change needs no reconnect
- Drive: agents work only in the agent folder (`GOOGLE_DRIVE_AGENT_FOLDER`); the documents page shows the whole Drive (searchable, preview, download incl. export, upload)
- Group support: categorize contacts, filter by group
- Fernet-encrypted token storage

**Prerequisite:** Google Cloud Console setup + OAuth flow. See [OAuth Broker](plugins/oauth.md).

> **Details:** [Google Suite Plugin](plugins/google-suite.md)

---

### Translator (DeepL)

**File:** `plugins/tools/translator/`

Text translation via DeepL API with automatic source language detection. 30+ languages, 500,000 characters/month free.

| Tool | Description | Tier |
|------|------------|------|
| `translate` | Translate text to a target language | READONLY |

> **Details:** [Translator Plugin](plugins/translator.md)

---

### Narrator (document → audio)

**File:** `plugins/tools/narrator/`

Narrates whole text documents from the workspace into one MP3 file — chunked and synthesized server-side, the text never passes through the LLM context. The engine comes from AIfred's list in the TTS-Suite; the voice (per engine) is configurable via the gear icon in the plugin tab.

| Tool | Description | Tier |
|------|-------------|------|
| `narrate_file` | Narrate a text file into one MP3 audio file | WRITE_DATA |
| `list_narrator_voices` | List the effective engine's voices | READONLY |

> **Details:** [Narrator Plugin](plugins/narrator.md)

---

### Typographus (Printer, CUPS)

**File:** `plugins/tools/printer/`

Prints files from the documents area through CUPS and reports printer state, warnings and supply levels. The printers come from CUPS; none is hard-wired in the plugin.

| Tool | Description | Tier |
|------|------------|------|
| `print_file` | Print a file from the documents area (copies, pages, duplex) | COMMUNICATE |
| `printer_status` | State, warnings, job queue and supply levels | READONLY |

> **Details:** [Printer Plugin](plugins/printer.md)

---

### Vigilantia (Camera + VLM)

**File:** `plugins/tools/vigilantia/`

Tools of the camera plugin Vigilantia — image snapshots, VLM analysis, face recognition, and watcher control. Built on top of the FrameHub frame-source pipeline and the Personarium identity database.

| Tool | Description | Tier |
|------|------------|------|
| `vigilantia_list_sources` | List available camera sources with status | READONLY |
| `vigilantia_rescan_sources` | Re-run source discovery (e.g. after hardware change) | READONLY |
| `vigilantia_capture` | Take a photo or record a film of a source | READONLY |
| `vigilantia_analyze` | Run a VLM analysis on a camera picture or film (pictures of the chat: core tool `describe_image`) | READONLY |
| `vigilantia_enroll_face` | Add a face to the Personarium database (identity enrollment) | WRITE_DATA |
| `vigilantia_start_watch` | Start a background watcher (motion + face + optional VLM) on a source | WRITE_DATA |
| `vigilantia_stop_watch` | Stop a running watcher on a source | WRITE_DATA |
| `vigilantia_list_active_watches` | List currently active watchers | READONLY |
| `vigilantia_query_events` | Search past camera events (filter by type, source, face id, time) | READONLY |

> **Details:** [Vigilantia plugin](plugins/vigilantia.md)

---

### Biblia (Bible)

**File:** `plugins/tools/bible/`

Bible access via a single tool: exact passage lookup for named references and thematic vector search, with the mode chosen automatically from the query.

| Tool | Description | Tier |
|------|------------|------|
| `search_bible` | Look up a passage or search thematically (mode auto-selected) | READONLY |

> **Details:** [Bible Plugin](plugins/bible.md)

---

### Judaica

**File:** `plugins/tools/judaica/`

Access to the Jewish source corpus (Tanakh, Talmud, Mishnah, Midrash, Halacha, classic Torah commentaries) via exact passage lookup or thematic vector search.

| Tool | Description | Tier |
|------|------------|------|
| `search_judaica` | Look up a source or search thematically (mode auto-selected) | READONLY |

> **Details:** [Judaica Plugin](plugins/judaica.md)

---

## Channel Plugins

Channel Plugins connect AIfred to external communication channels. Incoming messages are processed automatically with optional auto-reply.

> **Voice control:** Voice control runs via "FreeEcho.2" — custom firmware for the Amazon Echo Dot 2 that frees the device from cloud lock-in and turns it into a local voice interface. The device firmware lives in a separate project, but the AIfred-side integration is a full channel plugin in this repository (`plugins/channels/freeecho2_channel/`, see below).

**Outbound Markdown:** Agents reply in Markdown. Each channel converts that to a format its recipient can render via `BaseChannel.format_outbound()`. Email gets HTML + plain-text fallback (multipart/alternative), Telegram gets stripped plain text, Discord stays Markdown (rendered natively). Shared converters live in `aifred/lib/markdown_render.py` (`md_to_html`, `md_to_plain`). See [Plugin Development → Outbound Markdown Conversion](plugin-development.md#outbound-markdown-conversion) for the full pattern when writing a new channel.

### Email

**File:** `plugins/channels/email_channel/`

IMAP IDLE push-based email monitor with SMTP auto-reply.

**Features:**
- IMAP IDLE (push, no polling)
- Folder management (move, create, list)
- Flag management (read/unread/flagged)
- Auto-reply configurable per channel
- Optionally a second mailbox that agents can only read through `email_readonly` (tier WRITE_DATA)

> **Details:** [Email Plugin](plugins/email.md)

---

### Discord

**File:** `plugins/channels/discord_channel/`

Discord bot with channel and DM support.

**Features:**
- WebSocket/Gateway connection
- Sender allowlist (mandatory — see below)
- `/clear` slash command (resets the conversation AND purges channel
  messages where permissions allow)
- Channel and DM messages

**Allowlist (mandatory):** The bot only responds to user IDs listed in
the plugin settings (gear icon → *Allowed user IDs*, comma-separated).
An empty list means **nobody**; the `*` wildcard is **not** supported —
a world-open bot would let anyone drive your LLM. **Onboarding a new
user:** have them message the bot once — the attempt is rejected, but
their numeric user ID appears in the log
(`blocked message from user <ID>`); add that ID to the allowlist field.

> **Details:** [Discord Plugin](plugins/discord.md)

---

### Telegram

**File:** `plugins/channels/telegram_channel/`

Telegram bot via long polling.

**Features:**
- Sender allowlist (mandatory — see below)
- `/clear` deletes the conversation: context reset + bulk-delete of all
  tracked chat messages (Telegram limits apply: only messages the bot
  has seen/sent, younger than 48 h)
- Messages received while AIfred was down are caught up on start
  (Telegram buffers up to 24 h)
- Always replies to accepted messages (no auto-reply toggle)
- Setup guide: [Telegram Setup](telegram-setup.md)

**Allowlist (mandatory):** Same model as Discord — the bot only responds
to user IDs listed in the plugin settings (gear icon → *Allowed user
IDs*). Empty = nobody, `*` is **not** supported. **Onboarding a new
user:** have them message the bot once; their numeric user ID appears in
the log (`blocked message from <ID>`) — add it to the allowlist field.

> **Details:** [Telegram Plugin](plugins/telegram.md)

---

### FreeEcho.2 (Voice)

**File:** `plugins/channels/freeecho2_channel/`

Voice channel for the FreeEcho.2 device (see the voice-control note above). Incoming transcripts are answered like any other channel; replies are synthesised to audio via the plugin's own TTS engine.

**Features:**
- Own TTS engine, configured per plugin (independent of the browser)
- Always-reply channel (voice terminal)
- i18n + agent-specific prompts

**Auth token (recommended):** The plugin runs a WebSocket server the
device connects to. Set a shared secret in the channel settings (gear
icon → *Auth token*) **and** the same value in the Puck's web UI
(Server → *Auth token*): registrations without a matching token are
rejected before they can claim a device slot or drive the
STT→LLM→TTS pipeline. Without a token the server accepts any host that
can reach the port (a warning is logged on start). The explicit
*Authentication* switch next to the token field can disable the check;
only the literal "Off" does — fail-safe towards on.

---

### Vigilantia (Camera Surveillance)

**Code:** in the plugin's folder `aifred/plugins/tools/vigilantia/` (`frame_hub.py`, `vision_watcher.py`, `frame_sources/`, `vision_*.py`, since Paket 5c-4); the pages of the interface with their texts in `frontend/` and `i18n.json` of the same folder (since Paket 5c-5)

Continuous camera surveillance — Master Eye, background watchers, Casus event browser, Personarium identity database. Built on the FrameHub pipeline (frame sources: RTSP + V4L2 in `aifred/plugins/tools/vigilantia/frame_sources/`); the LLM-side tools are under [Vigilantia (Camera + VLM)](#vigilantia-camera--vlm).

**Features:**
- **Master Eye + per-source watchers** in the Message Hub worker process (survives browser disconnects)
- **Motion detection** via OpenCV MOG2 with configurable min-area ratio, warmup frames, event throttling
- **Face recognition** with insightface (`buffalo_l`), selectable execution provider (CUDA/CPU/CoreML), continuous-detection mode
- **Personarium**: identity database for enrollment (name + ID + group), multi-pose wizard, known/unsure/unknown classification via cosine similarity
- **Casus event browser**: filters (type, source, face ID), pagination, single-event VLM analysis, bulk mode with progress + cancel
- **pHash dedup + cluster mode**: perceptual hash on every event frame, near-duplicates are collapsed into clusters
- **Describer list** for bulk VLM analysis too — every occurrence asks the list; when none can describe, the run stops
- **Vigilantia feed live card** on the main page shows the last N events across all sources

The LLM-side tools (capture, analyze, enroll_face, start_watch etc.) are under [Vigilantia (Camera + VLM)](#vigilantia-camera--vlm); the surveillance is the persistent layer on top.

---

## Plugin Architecture

```
aifred/plugins/
├── tools/                  # Tool Plugins (LLM tools)
│   ├── workspace/          # Files & ChromaDB
│   ├── research/           # Web research
│   ├── sandbox/            # Code execution
│   ├── calculator/         # Math
│   ├── audio_player/       # Audio playback
│   ├── horarium/     # Scheduled tasks
│   ├── translator/         # DeepL translation
│   ├── narrator/           # document → MP3 (narrate_file)
│   ├── printer/            # printing + printer status (CUPS)
│   ├── vigilantia/         # Camera snapshots, VLM, face recognition
│   ├── bible/              # Bible lookup + thematic search
│   ├── judaica/            # Jewish source corpus
│   ├── epim/               # EPIM database
│   │   ├── tools.py
│   │   └── db.py
│   └── google_suite/       # Google Calendar + Contacts (OAuth)
│       ├── calendar/
│       └── contacts/
└── channels/               # Channel Plugins (communication)
    ├── email_channel/      # Email (IMAP/SMTP)
    ├── discord_channel/    # Discord bot
    ├── telegram_channel/   # Telegram bot
    └── freeecho2_channel/  # FreeEcho.2 voice terminal
```

**Auto-Discovery:** Any `.py` file with a `plugin` attribute (Tool) or `BaseChannel` subclass (Channel) is auto-discovered. No registration needed.

**Security Tiers:**

| Tier | Level | Examples |
|------|-------|---------|
| 0 | READONLY | Search, read, list |
| 1 | COMMUNICATE | Send email, Discord message |
| 2 | WRITE_DATA | Create, update, execute code |
| 3 | WRITE_SYSTEM | Delete, system operations |
| 4 | ADMIN | Shell access (not implemented) |

**Plugin Manager:** Plugins can be enabled/disabled at runtime via the UI modal (puts a `.disabled` marker into the plugin's folder; the code stays where it is).
