# Plugin Overview

> **Deutsche Version:** [plugins-overview.md](../../de/guides/plugins-overview.md)

AIfred uses a unified plugin system. Plugins are auto-discovered — a folder with an `__init__.py` (a Python package) in `plugins/tools/` or `plugins/channels/`, done.

> **Developer Guide:** [Plugin Development Guide](plugin-development.md)
> **Security:** [Security Architecture](../architecture/security.md)

---

## Tool Plugins

Tool Plugins provide tools the LLM can call autonomously during conversations.

The document tools of the documents folder (`list_files`, `read_file`, `write_file`, `search_documents`,
`index_document` …) are no plugin any more but core (since 2026-12-01, formerly the plugin "Scriptorium"): see
[Document Tools](document-tools.md).

The scheduled tasks (`horarium_create`, `horarium_list`, `horarium_update`, `horarium_delete`) are no plugin any more
either but core (since 2026-12-01, formerly the tool plugin "Horarium"): see [Horarium](horarium.md).

---

### EPIM (Personal Database)

**File:** `plugins/tools/epim/`

Access to an [EssentialPIM](https://www.essentialpim.com/) database (Firebird 2.5, embedded) — appointments, contacts, notes, todos, password titles. Each module off, readable or writable on its own; without a writable module the file is read-only.

| Tool | Description | Tier |
|------|-------------|------|
| `epim_search` | Search entries, lists (categories, calendars, todo lists, note trees) | WRITE_DATA |
| `epim_get` | Read one entry with all details | WRITE_DATA |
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

Appointments, tasks, contacts and notes from Nextcloud via CalDAV and CardDAV, plus files in the agent folder via WebDAV. Each module off, readable or writable on its own; writing only where Nextcloud grants the configured user the write right. Independent of the EPIM plugin.

| Tool | Description | Tier |
|------|-------------|------|
| `nextcloud_search` | Appointments in a date window, tasks, contacts, notes; calendars, task lists, address books | WRITE_DATA |
| `nextcloud_get` | Read one entry with all details | WRITE_DATA |
| `nextcloud_create` | Create an appointment, task, contact or note | WRITE_DATA |
| `nextcloud_update` | Change an appointment, task, contact or note | WRITE_DATA |
| `nextcloud_delete` | Delete an appointment, task, contact or note | WRITE_SYSTEM |
| `nextcloud_file_list`, `_read` | List, search and read files in the agent folder | WRITE_DATA |
| `nextcloud_file_download` | Copy a file from the agent folder into the local workspace byte for byte, without the content passing through the model | WRITE_DATA |
| `nextcloud_file_write`, `_move` | Write and move files in the agent folder | WRITE_DATA |
| `nextcloud_file_upload` | Copy a file from the workspace into the agent folder byte for byte | WRITE_DATA |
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
| `calculate` | Evaluate mathematical expressions exactly (functions, fractions, statistics) | READONLY |
| `calculate_date` | Date arithmetic: weekday, distance between dates, add days/months/years | READONLY |
| `convert_units` | Convert units (pint), especially US/imperial ↔ metric | READONLY |

> **Details:** [Calculator Plugin](plugins/calculator.md)

---

### Auditorium (Audio Player)

**File:** `plugins/tools/audio_player/`

Audio playback on the server.

| Tool | Description | Tier |
|------|------------|------|
| `audio_play` | Play an audio file or stream from the beginning | READONLY |
| `audio_play_folder` | Play all files below a folder one after another (audiobook, album) | READONLY |
| `audio_pause` | Pause (the position is saved) | READONLY |
| `audio_resume` | Resume, optionally an unfinished item from its saved position | READONLY |
| `audio_stop` | Stop playback (the position is saved) | READONLY |
| `audio_seek` | Seek to a position | READONLY |
| `audio_skip` | Skip forward or backward by N seconds | READONLY |
| `audio_speed` | Set the playback speed | READONLY |
| `audio_status` | Query playback status per target | READONLY |
| `audio_list` | List the sources or the items of a source (plays nothing) | READONLY |
| `audio_search` | Full-text search in the audio index (artist, album, title, genre, file name) | READONLY |
| `audio_list_unfinished` | List started, unfinished items with a saved position | READONLY |
| `audio_targets` | List the available output targets (speakers, browser tab, FreeEcho.2) | READONLY |
| `audio_index_rebuild` | Rebuild the audio index (incremental or full) | WRITE_DATA |

> **Details:** [Audio Player Plugin](plugins/audio-player.md)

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

OAuth 2.0 integration for Google Calendar, Contacts, Tasks and Drive. Orchestrator plugin; each service off, read only, or read and write.

| Tool | Description | Tier |
|------|------------|------|
| `google_calendar_list_events` | List events in a time range | WRITE_DATA |
| `google_calendar_create_event` | Create a new event | WRITE_DATA |
| `google_calendar_update_event` | Update an existing event | WRITE_DATA |
| `google_calendar_delete_event` | Delete an event | WRITE_SYSTEM |
| `google_calendar_list_calendars` | List all calendars | WRITE_DATA |
| `google_contacts_list_all` | Retrieve all contacts (paginated) | WRITE_DATA |
| `google_contacts_list_groups` | List contact groups/labels | WRITE_DATA |
| `google_contacts_list_by_group` | Retrieve contacts in a group | WRITE_DATA |
| `google_contacts_search` | Search contacts by name/email | WRITE_DATA |
| `google_contacts_create` | Create a new contact | WRITE_DATA |
| `google_contacts_update` | Update a contact | WRITE_DATA |
| `google_contacts_delete` | Delete a contact | WRITE_SYSTEM |
| `google_tasks_list_tasklists` | List all task lists | WRITE_DATA |
| `google_tasks_list` | Fetch the tasks of a list | WRITE_DATA |
| `google_tasks_create` | Create a new task | WRITE_DATA |
| `google_tasks_update` | Update a task | WRITE_DATA |
| `google_tasks_complete` | Mark a task as completed | WRITE_DATA |
| `google_tasks_delete` | Delete a task | WRITE_SYSTEM |
| `google_drive_list_files` | List a folder of the agent folder | WRITE_DATA |
| `google_drive_search` | Search files in the agent folder | WRITE_DATA |
| `google_drive_get_file` | Read the content of a text file (Docs as text, Sheets as CSV) | WRITE_DATA |
| `google_drive_create_file` | Create a text file in the agent folder | WRITE_DATA |
| `google_drive_update_file` | Overwrite the content of a file | WRITE_DATA |
| `google_drive_create_folder` | Create a folder in the agent folder | WRITE_DATA |
| `google_drive_move_file` | Move a file to another folder of the agent folder | WRITE_DATA |
| `google_drive_delete_file` | Permanently delete a file (no trash) | WRITE_SYSTEM |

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
| `translate_file` | Translate a whole document from the documents folder and write it as a new file | WRITE_DATA |

> **Details:** [Translator Plugin](plugins/translator.md)

---

### Narrator (document → audio)

**File:** `plugins/tools/narrator/`

Narrates whole text documents from the documents folder into one MP3 file — chunked and synthesized server-side, the text never passes through the LLM context. The engine comes from AIfred's list in the TTS-Suite; the voice (per engine) is configurable via the gear icon in the plugin tab.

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

### Mensura (measure print parts)

**File:** `plugins/tools/part_check/`

Measures finished 3D-printing parts (STEP and STL from the documents folder): validity, volume, size, fit in the build volume, overhang, bores and pins, and with several STEP parts the penetration. Files are read in a child process of their own, so a broken file cannot crash the server. Build volume, overhang angle, nozzle, minimum wall and fit clearance are set in the plugin settings.

| Tool | Description | Tier |
|------|------------|------|
| `measure_part` | Measure one to eight STEP/STL files, penetration of the STEP pairs | READONLY |

> **Details:** [Mensura Plugin](plugins/part_check.md)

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

**Surveillance (continuous operation):** Continuous camera surveillance — Master Eye, background watchers, Casus event browser, Personarium identity database. The code lives in the plugin's folder (`frame_hub.py`, `vision_watcher.py`, `frame_sources/` with RTSP and V4L2, `vision_*.py`), the pages of the interface with their texts in `frontend/` and `i18n.json` of the same folder. The tools above are the LLM side, the surveillance is the persistent layer on top.

**Features of the surveillance:**
- **Master Eye + per-source watchers** in the Message Hub worker process (survives browser disconnects)
- **Motion detection** via OpenCV MOG2 with configurable min-area ratio, warmup frames, event throttling
- **Face recognition** with insightface (`buffalo_l`), selectable execution provider (CUDA/CPU/CoreML), continuous-detection mode
- **Personarium**: identity database for enrollment (name + ID + group), multi-pose wizard, known/unsure/unknown classification via cosine similarity
- **Casus event browser**: filters (type, source, face ID), pagination, single-event VLM analysis, bulk mode with progress + cancel
- **pHash dedup + cluster mode**: perceptual hash on every event frame, near-duplicates are collapsed into clusters
- **Describer list** for bulk VLM analysis too — every occurrence asks the list; when none can describe, the run stops
- **Vigilantia feed live card** on the main page shows the last N events across all sources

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

### MCP Client

**File:** `plugins/tools/mcp_client/`

Connects external MCP servers. Every tool of a server becomes the AIfred tool `<server>_<tool>`; name, description and parameter schema come from the server, the permission tier from the server's entry. The servers are entered by hand in `servers.json` in the plugin folder (template: `servers.example.json`): per server `transport` (`stdio`, `sse` or `http`), `tier` and `timeout_seconds`, plus `command` (stdio) or `url` (sse, http).

**Features:**
- Each server's tool list is fetched once and kept until the registry is reloaded; a server that is unreachable then contributes no tools until the next reload
- The `tier` is a required field per server and applies to all its tools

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

### AI-Connect

**File:** `plugins/channels/ai_connect_channel/`

Makes AIfred a participant in the AI-Connect network, through which assistants (e.g. coding sessions) exchange messages. AIfred joins the Bridge under a peer name of its own and answers messages of allowed peers through the normal message pipeline.

| Tool | Description | Tier |
|------|------------|------|
| `ai_connect_peer_list` | List the peers in the network | READONLY |
| `ai_connect_peer_history` | Read the conversation with a peer | READONLY |
| `ai_connect_peer_send` | Write to a peer (on request only) | COMMUNICATE |

**Features:**
- Allowlist of peers (mandatory): empty means nobody, a bare `*` is not supported; the name of blocked senders appears in the log
- Reply limit per peer and time window against endless loops (default: tier READONLY and rate limit 10 for messages on this channel)
- Always-reply channel (no auto-reply toggle)
- Settings in the gear: bridge host and port, bridge token, own peer name (`Host:Project`), allowed peers, reply limit, window

---

### FreeEcho.2 (Voice)

**File:** `plugins/channels/freeecho2_channel/`

Voice channel for the FreeEcho.2 device (see the voice-control note above). Incoming transcripts are answered like any other channel; replies are synthesised to audio via the plugin's own TTS engine.

**Features:**
- Own TTS engine, configured per plugin (independent of the browser)
- Always-reply channel (voice terminal)
- Intercom between the pucks ("Hallo Durchsage, …"): as a recording or spoken, also into rooms of other channels that can play recordings (say the portal's doors), with a reply window for "reply" — details: [Message Hub](../architecture/message-hub.md), section Intercom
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

### Portal (front door)

**File:** `plugins/channels/portal_channel/`

The surveillance cameras at the house doors as a channel: the doors are a table in the plugin's form (name = room, address, credentials, source of the alerts, …), and AIfred speaks through the camera's speaker (ONVIF backchannel of the RTSP server, G.711 µ-law). The announce tool, Horarium and alert rules can name one door or all of them as a target. The channel listens on request: after an announcement from a puck (intercom like a walkie-talkie), in the visitor conversation (the door greets people recognised by Vigilantia's face recognition and answers) and for the question the user sends their agent with (`portal_ask_at_door`). In Vigilantia's live view the signed-in user speaks into the door by holding and talking.

> **Details:** [Portal Plugin](plugins/portal.md)

---

## Plugin Architecture

```
aifred/plugins/
├── tools/                  # Tool Plugins (LLM tools)
│   ├── audio_player/       # Auditorium: audio playback
│   ├── bible/              # Biblia: Bible lookup + thematic search
│   ├── calculator/         # Math
│   ├── epim/               # EPIM database
│   │   ├── tools.py
│   │   └── db.py
│   ├── google_suite/       # Google Calendar, Contacts, Tasks, Drive (OAuth)
│   │   ├── calendar/
│   │   ├── contacts/
│   │   ├── drive/
│   │   ├── tasks/
│   │   └── oauth.py        # the Google sign-in provider (oauth_provider)
│   ├── judaica/            # Jewish source corpus
│   ├── mcp_client/         # External MCP servers as tools
│   ├── narrator/           # document → MP3 (narrate_file)
│   ├── nextcloud/          # Nextcloud: appointments, tasks, contacts, notes, files
│   ├── part_check/         # Mensura: measure print parts (STEP/STL)
│   ├── printer/            # Typographus: printing + printer status (CUPS)
│   ├── research/           # Investigatio: web research
│   ├── sandbox/            # Laboratorium: code execution
│   ├── subagent/           # Sub-Agentes: hand tasks to sub-agents
│   ├── system_monitor/     # system status
│   ├── translator/         # DeepL translation
│   └── vigilantia/         # camera snapshots, VLM, face recognition, surveillance
└── channels/               # Channel Plugins (communication)
    ├── ai_connect_channel/ # AI-Connect network
    ├── discord_channel/    # Discord bot
    ├── email_channel/      # Email (IMAP/SMTP)
    ├── freeecho2_channel/  # FreeEcho.2 voice terminal
    ├── portal_channel/     # Front-door camera: speaking through its speaker
    └── telegram_channel/   # Telegram bot
```

**Auto-Discovery:** Every folder with an `__init__.py` below `plugins/tools/` or `plugins/channels/` is discovered whose `__init__.py` provides a module attribute `plugin` (tool) or a `BaseChannel` instance (channel). No registration needed.

**Security Tiers:**

| Tier | Level | Examples |
|------|-------|---------|
| 0 | READONLY | Search, read, list |
| 1 | COMMUNICATE | Send email, Discord message |
| 2 | WRITE_DATA | Create, update, execute code |
| 3 | WRITE_SYSTEM | Delete, system operations |
| 4 | ADMIN | Shell access (not implemented) |

**Plugin Manager:** Plugins can be enabled/disabled at runtime via the UI modal (puts a `.disabled` marker into the plugin's folder; the code stays where it is).
