# Configuration & Operation

> **Deutsche Version:** [configuration.md](../../de/guides/configuration.md)

Backends, settings, speech output (TTS-Suite), reasoning, history
compression, the vector store, environment variables and plugin settings, the
main `config.py` knobs, performance tuning and what multi-user operation means.
Installation and services: [Deployment Guide](deployment.md).

---

## Backends

Switchable in the UI settings:

| Backend | Models | Notes |
|---|---|---|
| **llama.cpp** via llama-swap | GGUF | Best raw performance and full GPU control; 3-tier setup **llama-swap** (Go proxy, model management) → **llama-server** → **llama.cpp**. Autoscan + calibration, see [llama.cpp setup](llamacpp-setup.md) |
| **vLLM** | safetensors checkpoints (e.g. NVFP4, MXFP4, FP8) | Runs as `-vllm` entries **under llama-swap**, same URL and catalog as llama.cpp; own calibration, see [vLLM calibration](../architecture/calibration-vllm.md) |
| **Ollama** | GGUF | Easiest setup, automatic model management |
| **Cloud APIs** | provider models | Claude (Anthropic), Qwen (DashScope), DeepSeek, Kimi (Moonshot) — OpenAI-compatible |

**Cloud APIs** need only the key in `.env` (`ANTHROPIC_API_KEY`,
`DASHSCOPE_API_KEY`, `DEEPSEEK_API_KEY`, `MOONSHOT_API_KEY`). The DashScope key
also serves the cloud TTS engine Qwen-Audio 3 (see [Speech output](#speech-output-tts)). Model lists are
fetched live from the provider's `/models` endpoint; each provider remembers its
last model; `-vl` variants are kept out of the main-LLM dropdown; token usage
appears in the debug console. Handy for trying large models without hardware,
for laptops without a GPU, or to compare cloud and local quality. History
compression is done by the model that is running or speaks next (see below).

**GPU compatibility:** at startup AIfred reads each GPU's compute capability
and warns when a backend can only use some of the cards or none of them
(`aifred/lib/gpu_detection.py`).

---

## Settings

Global settings live in `data/settings.json`, written by the UI, the REST API
(`PATCH /api/settings`, the agents' models and switches through `PATCH /api/agents/{id}/choices`)
and the Message Hub alike.

- **`backend_models`** is the single source of truth for every model role, per
  backend — switching backends restores that backend's models:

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
      "aifred": { "temperature": 0.7, "reasoning": true, "thinking_by_model": { "<base id>": "high" } }
    }
  }
  ```

  An empty role falls back to AIfred's model. Every agent (custom ones too) has
  its own entry.
- **`agent_tuning`** holds per-agent sampling, temperature, reasoning, personality and
  speed-variant toggles, plus `thinking_by_model`: the agent's thinking choice per model
  (`off`, `on` or a level). A model without an entry thinks as the agent's
  `toggles.thinking` in `agents.json` says.
- On first start the defaults from `aifred/lib/config.py`
  (`BACKEND_DEFAULT_MODELS`) are used.
- Per-session settings (agent, discussion mode) are **not** here
  but in the session file — see [REST API → Global vs. per-session](rest-api.md#global-vs-per-session).

- **`tts_escalation`** (and `tts_toggles_per_engine`, `tts_agent_voices_per_engine`) hold the speech output, see below.

**Sampling persistence**

| Parameter | On restart | On model change |
|---|---|---|
| Temperature | kept | reset to YAML |
| Top-K, Top-P, Min-P, repeat penalty | reset to YAML | reset to YAML |

Source of truth for the sampling defaults are the `--temp`, `--top-k`,
`--top-p`, `--min-p`, `--repeat-penalty` flags of the model's entry in
`~/.config/llama-swap/config.yaml`.

---

## Speech output (TTS)

Speech is made by the **TTS-Suite**, a separate service ([Peuqui/TTS-Suite](https://github.com/Peuqui/TTS-Suite),
default `127.0.0.1:5090`, system unit `tts-suite@<user>`). AIfred keeps only its own **list** and
sends it with every reading; the service decides which entry speaks, starts the containers on
demand and announces a voice change. Edit the list in the **TTS tab of the Agent Editor** (order,
on/off, status per entry, speech unit); switching speech output on or off and autoplay are on the
main page.

- **Entry** = engine plus place: `{"engine": "<key>", "host": null | "<host name>", "enabled": true}`
  in `tts_escalation` (`data/settings.json`). `host: null` means this machine (or the cloud for
  cloud engines). Which engines and hosts exist is the service's catalog; AIfred reads and
  switches the list, it adds and removes nothing. Hosts (other machines with engines) are part of
  the service's configuration (`~/.config/tts-suite/config.json`); `tts_hosts` in `settings.json`
  is obsolete.
- **Fresh install:** Qwen3-TTS local → XTTS local → Qwen-Audio 3 → Piper → Edge → browser.
- **Voice, speed, pitch** are per agent and engine (`tts_agent_voices_per_engine`; defaults from
  `agents.json`).
- **Announcements from outside** (`POST /api/audio/announce`) have a voice of their own per engine, in the
  voices table of the *Audio* page as the row *Announcements* (only while the Echo channel is on; saved as
  `announce-voice` in `tts_agent_voices_per_engine`). Without a choice of its own (the default, "like AIfred")
  AIfred's voice speaks on that engine. The voice belongs to the sender: the row *Announcements* speaks when the
  bubble shows no agent as its sender (announce interface, intercom messages and their feedback, alerts from
  cameras and the system); announcements by an agent (`freeecho2_announce`) and by a job speak in the voice of
  their agent.
- **Speech unit** — `sentence`, `paragraph` or `whole` — is one setting per engine, valid for all
  agents and channels (`tts_toggles_per_engine`).
- **VRAM:** the calibrated profile `<model>-tts-<engine>` leaves room for the engine; before a model
  cold-starts, [GPU-Orc](deployment.md#9c-clearing-the-cards-gpu-orc) clears its cards, local TTS
  engines included.
- **Service not reachable:** TTS paths fail loudly (the browser voice takes over if enabled); the
  rest of AIfred keeps working.

Details: [TTS-Suite, list, unit, announcements](../architecture/tts-suite.md),
[Audio pipeline](../architecture/audio-pipeline.md).

---

## Speech input (STT)

Speech recognition is done by the **STT-Suite** (its own container, port 5080, details:
[installation](deployment.md#9b-speech-input-stt-suite)). AIfred sets only the **preferred device**,
in the **STT tab of the Agent Editor**: *Automatic* (default), *CPU only* or *GPU only*. It goes to
the service as `device=auto|cpu|cuda` and is the same for browser, Echo Dot and files. Engine, model
and quality per device, the order of the automatic mode and the memory margin are on the STT-Suite's
own page (`/stt-suite/ui/` behind the proxy).

**Dictation in the browser** (button *Recording*): the switch **Dictation into the input field first (to edit)**
on the *Audio* page (section *Speech input*, `show_transcription` in `settings.json`) decides where the
recognised text goes.

- **On:** the text lands in the input field (appended to text already there); you correct it and send
  it yourself.
- **Off:** the text goes straight to the AI: the server starts the turn itself (`lib/dictation.py`, the
  same path as a typed message). Once the text is recognised nothing is lost: the turn runs to its end
  and is saved even if you then close the tab or lock the phone. If you dictate while AIfred is still
  answering, the dictation waits in the session's queue and goes out afterwards, in order; while the
  agent works with tools, it takes the dictation in between two tool rounds already if the switch below
  the input field (speech bubble with a plus) is on. If the connection breaks while the recording is
  still uploading, the recording is lost.
- If AIfred finds an e-mail address or a link in the text, it always lands in the input field,
  because speech recognition often gets those wrong.

The switch applies to all sessions (`show_transcription` in `settings.json`).

## Reasoning and thinking

Two independent toggles per agent in the LLM settings:

| Toggle | Effect |
|---|---|
| 💭 **Reasoning** | Injects the chain-of-thought instructions (prompt layer 2) — works with every model, instruct models benefit most |
| 🧠 **Thinking** | Sends `enable_thinking` to thinking-capable models (Qwen3, QwQ, NemoTron, …) so they produce `<think>` blocks |

- **Reasoning effort:** for models whose chat template knows levels
  (e.g. `low` … `xhigh`), a per-agent selector picks one; empty means the
  template's default, shown in the label.
- **Only what the model can do:** the 🧠 menu offers "Off" only where the model's template can
  turn thinking off (GLM-5.3 always thinks), and nothing but "Off" for a model without a
  thinking phase (Qwen3-VL Instruct). This is read from the template, not from the model name.
- **Per model:** the choice is stored per agent row and model. Switching a row to another
  model brings back the choice it last had on that model; a model it never ran on starts
  from the agent's default in `agents.json`. The same model can think differently in two
  rows — e.g. GLM as main model with one level for chat and GLM in the vision row with
  another one for image descriptions.
- **Image descriptions** (camera, `describe_image`, `vigilantia_analyze`, event analysis, the Symposion
  description) are the vision agent's task: they think as the vision row says for the
  model that describes, whether that is the vision LLM, a describer of another machine or
  the main model. A chat image the main model answers itself (VL Direct) follows the row
  of the agent that answers.
- Reasoning output appears as a collapsible with model name and inference time.
- Temperature is independent of reasoning (each agent's own value in the sampling table).
- The Automatik-LLM always runs with thinking off — its decisions are fast and
  structured.
- Tool chains with vision: turn **thinking off for the vision LLM** — reasoning
  models with speculative decoding (MoE/MTP) can swallow tool calls after
  thinking.

---

## History compression

A check runs **before** every LLM call. At 85 % context utilisation the oldest
messages are compressed into a summary. The same thresholds apply **within a turn**, in the
tool loop (see below):

| Parameter (`config.py`) | Value | Meaning |
|---|---|---|
| `HISTORY_COMPRESSION_TRIGGER` | 0.85 | compress at 85 % utilisation |
| `HISTORY_COMPRESSION_TARGET` | 0.3 | target after compression (room for ~2 round trips) |
| `HISTORY_SUMMARY_MAX_RATIO` | 0.2 | at most 20 % of the context for summaries |
| `TOOL_LOOP_KEPT_ROUNDS` | 2 | tool rounds of the running turn the in-turn compression never touches |

**Algorithm**
1. Pre-check before each LLM call, trigger at 85 %
2. Maximum number of summaries from the context size (20 % budget / 500 tokens, capped at 10)
3. Too many summaries → the oldest is dropped first (FIFO)
4. Collect the oldest messages until less than 30 % remain
5. Compress them into a summary, in a request of its own without a length limit: the model writes as much as the content needs (streamed, the timeout counts between two chunks; fixed structure with sections, prompt `utility/history_summarization`)
6. New history = [summaries] + [remaining messages]

| Context | Trigger | Target |
|---|---|---|
| 7K | 5,950 tok | 2,100 tok |
| 40K | 34,000 tok | 12,000 tok |
| 200K | 170,000 tok | 60,000 tok |

The token estimate ignores `<details>`, `<span>` and `<think>` blocks (they are
not sent to the LLM). Summaries appear inline in the chat where compression
happened, as collapsibles; the FIFO limit only applies to `llm_history` — the
visible `chat_history` keeps every summary.

**Within a turn (tool loop):** when a request's context reaches the trigger during its tool rounds
(measured as before: the server-reported fill plus the new tool results), the loop (`tool_loop._Turn._compress`)
works in two stages, like Claude Code. Stage 1 needs no model (`context_manager.clear_old_tool_results`): in every
tool round except the last two it replaces the result of each call with the text later turns see of it
(`function_calling.history_result_text`), where that is shorter; the calls with their arguments stay. When that
reaches the target, the compression ends there (debug line "old tool results cleared, no handover needed").
Otherwise stage 2, the handover: the working model writes its handover to itself in the SAME request. To the
messages (after stage 1) the loop appends only one instruction (role user, prompt `utility/handover`); system
prompt, history and tool definitions stay unchanged so the server's prefix cache holds. The tools are sent along
(many templates put them at the very front of the prompt) but the model may not call one
(`LLMOptions.forbid_tool_calls`: `tool_choice="none"`; Ollama has no such switch, there a call that comes back is not
run); thinking is off. There is no length limit and nothing is cut off. Afterwards the request consists of the system
message(s), the handover as a context message and the user's question verbatim; tool rounds and earlier
conversation are gone, the handover names the state and what to read again. The handover round does not count as a
tool round and does not appear in the bubble. An empty, cut-off (`finish_reason=length`) or failed handover is
logged loudly and leaves the messages as stage 1 left them. The model that is running hands over (before a message
the first speaker's summarizes, between the speakers of a debate the next one's); a second model is never loaded. This only affects the messages of this request; the stored history
stays, and before the next message compression works as usual. Only if the context is still over the trigger
afterwards does the tool phase end as before: no more tools, the `utility/context_guard` note, the answer.

---

## ChromaDB: documents & agent memory

ChromaDB runs in Docker (data in `data/chromadb/`) and holds two kinds of
collections, both embedded with **bge-m3** (multilingual, 8192-token context,
1024 dimensions; `aifred/lib/embeddings.py`):

| Collection | Content | Access |
|---|---|---|
| `aifred_documents` | Indexed documents (token-accurate chunks) | `search_documents` tool; Document UI and the core's document tools |
| `agent_memory_<agent_id>` | Per-agent long-term memory | Recalled before an answer: the index of all entries, in full the newest and those matching the request (semantic search via bge-m3 over the first `AGENT_MEMORY_QUERY_MAX_CHARS` characters of the request, default 8,000); memory tools for the agent |

The embedding model is served by the llama-swap embed profile or, as second
choice, by Ollama (`ollama pull bge-m3`). Bulk indexing runs in GPU mode, single
queries in CPU mode (no VRAM competition with the active LLM).

Web research results are **not** stored — every research runs fresh.

**Maintenance:** browse and delete entries in the settings modal (Database and
Memory tabs). `scripts/chromadb-vacuum.sh` returns space freed by deletes to the
OS (stops the container for a few seconds).

**Reset** (deletes indexed documents and memories):

```bash
cd docker
docker compose stop chromadb
sudo rm -rf ../data/chromadb/   # created by the container as root
docker compose up -d chromadb
```

A single collection can be deleted in the settings modal or via the Python
client (`chromadb.HttpClient(host='localhost', port=8000).delete_collection(...)`).

---

## Environment variables and plugin settings

Two places, depending on what a value is:

- **`.env`** (process environment): secrets and tunables read at start. The UI
  writes secrets there. Base set: [Deployment → Environment](deployment.md#environment-env).
- **Plugin settings** (Plugin Manager): non-secret options of a plugin, stored in
  the `settings.json` next to the plugin. They are not environment variables
  even though they carry upper-case keys.

Additional `.env` keys read by the code (names and meaning only):

| Key | Meaning |
|---|---|
| `ANNOUNCE_API_TOKEN` | Bearer token for `POST /api/audio/announce` (503 without it) |
| `ANNOUNCE_PAUSE_MS` | Default pause between paragraphs |
| `LIST_DEFAULT` | Default size of a list or search (20). The answer always names the total, more can be fetched |
| `READ_MEMORY_GUARD_BYTES` | What may sit in memory at once while reading (25 MiB): a file, a line, a web page. What the model sees follows its context (`lib/tool_output_cap.py`) |
| `READ_FILE_CHUNK_THRESHOLD_KB` | From this size (30 KB) the `read_file` description tells the model to read in line ranges |
| `SANDBOX_TIMEOUT_SECONDS` | Wall-clock limit of one code-execution run (120 s; read in the sandbox plugin's `config.py`) |
| `SANDBOX_MAX_RAM_MB`, `SANDBOX_MAX_FILE_SIZE_MB`, `SANDBOX_MAX_PROCESSES` | Safety limits of code execution (sandbox plugin) |
| `SECURITY_MAX_TOOL_CHAIN_DEPTH`, `SECURITY_MAX_IDENTICAL_TOOL_CALLS`, `SECURITY_RATE_LIMIT_WINDOW_SEC` | Protection against tool loops and flooding |
| `AUDIO_UPLOAD_MAX_MB`, `HTML_PREVIEW_MAX_FILES`, `LOOKUP_CACHE_MAX_BYTES`, `VLLM_CALIBRATION_CACHE_MAX_GIB`, `VLLM_PRODUCTION_CACHE_MAX_GIB`, `VLLM_PRODUCTION_CACHE_MAX_AGE_DAYS` | Memory and disk |
| `FREEECHO2_PAUSE_ACK_TIMEOUT_SEC` | How long to wait for the puck's confirmation after pausing a running stream before an announcement; otherwise the announcement is dropped |
| `TTS_CONTROL_API_TOKEN` | Bearer token of the TTS start/stop API used by the service control page |
| `GPU_RELEASE_API_TOKEN` | Bearer token of the GPU release (`/api/gpu/holders`, `/api/gpu/release`): GPU-Orc ends the face worker with it to clear its card |
| `GPU_ORC_URL` | Address of this machine's GPU-Orc (default `http://127.0.0.1:5070`). **Empty = GPU-Orc off:** nothing is asked, nothing is logged, models load directly, the traffic light is green, no hold is respected, no work is reported. The installer sets it empty when GPU-Orc is not installed |
| `GPU_ORC_HOLD_POLL_S` | While somebody holds the cards (GPU-Orc `/hold`), work inside a turn (model requests, image descriptions, embeddings on a card) waits before its request and asks again every this many seconds (default 10); work outside a turn is refused (see deployment, GPU-Orc) |
| `OUTBOUND_ATTACHMENT_MAX_BYTES` | Largest file a channel send tool may attach |

Plugin settings worth knowing:

| Plugin | Key | Meaning |
|---|---|---|
| Google Suite | `GOOGLE_DRIVE_AGENT_FOLDER` | Name of the one Drive folder the agents work in (created if missing). They read, write, move and delete inside it and nowhere else; the folder itself cannot be changed or deleted by them. The documents page is not bound to it |
| Google Suite | `GOOGLE_MODULE_CALENDAR`, `GOOGLE_MODULE_CONTACTS`, `GOOGLE_MODULE_TASKS`, `GOOGLE_MODULE_DRIVE` | Per Google service `off`, `read` or `write` (enforced by AIfred; a service newly switched on needs one reconnect); Drive off also removes it from the documents page |
| FreeEcho.2 | `FREEECHO2_LANGUAGE` | Household language: `de` or `en` (STT language prior, prompt language, tool replies) |
| FreeEcho.2 | `FREEECHO2_NOTIFICATION_START_TONE`, `FREEECHO2_NOTIFICATION_END_TONE` | Whether announcements request the start tone (ding) and end tone (dong); which sound that is, the puck decides |
| Printer | `PRINTER_DEFAULT` | Default printer, chosen from what CUPS lists (a single printer is picked automatically) |
| Printer | `PRINTER_MAX_COPIES` | Upper bound for `copies` in `print_file` |

---

## Other `config.py` knobs

```python
# Security
SECURITY_MAX_TOOL_CHAIN_DEPTH = 100  # tool calls per request

# Default models per backend
BACKEND_DEFAULT_MODELS = {...}       # Ollama: qwen3.5:4b for every agent and for vision
```

URLs: `LLAMACPP_URL` (default `http://localhost:11435/v1`, llama-swap — also
used by vLLM) and the Ollama default `http://localhost:11434`.

The Ollama client has no HTTP timeout (`httpx.Timeout(None)`), so long first
tokens on big research contexts do not abort.

**Restart button** in the UI: runs `systemctl restart aifred-intelligence`
(needs the [Polkit rule](deployment.md#polkit-rule-restart-without-sudo)); the
browser reloads after a short delay, sessions are kept.

---

## Performance

### Ollama: `OLLAMA_NUM_PARALLEL=1`

Ollama's default of 2 parallel slots **doubles the KV-cache allocation** for a
slot a single user never uses. With 1, a 30B model fitted ~222K context instead
of ~111K on the same GPUs.

```bash
sudo mkdir -p /etc/systemd/system/ollama.service.d/
sudo tee /etc/systemd/system/ollama.service.d/override.conf << 'EOF'
[Service]
Environment="OLLAMA_NUM_PARALLEL=1"
EOF
sudo systemctl daemon-reload
sudo systemctl restart ollama
```

Keep 2+ only for real concurrent multi-user load. Recalibrate afterwards.

### llama.cpp vs. Ollama

Historical measurement (Qwen3-30B-A3B Q8_0, 2× Tesla P40); the relative
advantage carries over to newer hardware:

| Metric | llama.cpp | Ollama | Advantage |
|---|:---:|:---:|:---:|
| Time to first token | 1.1 s | 1.5 s | llama.cpp −27 % |
| Generation | 39.3 tok/s | 27.4 tok/s | llama.cpp +43 % |
| Prompt processing | 1,116 tok/s | 862 tok/s | llama.cpp +30 % |
| Intent detection | 0.8 s | 0.7 s | similar |

Choose **llama.cpp** for speed, multi-GPU tensor-split control and large
contexts; **Ollama** for the quickest start. Recommended llama-server parameters
per model: [Model Parameters](../benchmarks/model-params.md).

---

## Multiple users

AIfred is a **personal assistant** — built for one user, fine for a household
of two or three.

**Per user:**
- Accounts with password (bcrypt) and a registration whitelist, managed with
  `aifred-admin` (see [Deployment](deployment.md#user-management))
- Chat sessions belong to their owner (`data/sessions/`) and are reachable from
  any device after login
- Each browser tab streams its own answers; external identities (Telegram ID,
  e-mail address) map to AIfred users via `data/user_mapping.json`

**Shared by everyone:**
- Backend, models and the settings in `data/settings.json` — a model change by
  one user applies to all
- The GPUs: requests are processed one after another

Running requests are safe (their parameters are already with the backend); the
*next* request of another user uses the new settings. Changes to agents, jobs, sessions,
memory and plugins reach open tabs through the event stream; a tab reads the general settings at login and after its
own changes, and the model quick-pick when it is opened. Another user's change shows up there only after reloading the
page or reopening the quick-pick.

This is deliberate: local hardware runs one set of models efficiently, not one
per user. AIfred is not a multi-tenant service — no quotas, no per-user
settings, and every logged-in user can change global settings. Give accounts
only to people you trust.

---

## Troubleshooting

**Service does not start**
```bash
journalctl -u aifred-intelligence -n 50
systemctl status llama-swap ollama
```

**Restart button has no effect** — check the Polkit rule
(`/etc/polkit-1/rules.d/10-aifred.rules`, see [Deployment](deployment.md#polkit-rule-restart-without-sudo)).

**Model missing, skip list, OOM** — see [Deployment → Troubleshooting](deployment.md#12-troubleshooting).

**Debug log:** `tail -f data/logs/aifred_debug.log` (created afresh at service start, an old file over 1 MB is moved aside as `.old`; scripts that import the lib at most append, with `AIFRED_CLI_MODE` they write nothing)
