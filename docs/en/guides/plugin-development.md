# Plugin Development Guide

> **Deutsche Version:** [plugin-development.md](../../de/guides/plugin-development.md)

AIfred uses a unified plugin system. All plugins live in `aifred/plugins/`. System code (interfaces, registry, security) lives in `aifred/lib/`.

> **Security:** Full security architecture: [docs/en/architecture/security.md](../architecture/security.md).
> TL;DR: Every Tool needs a `tier`, credentials only via `broker.get()`.

---

## Plugin Types

### Tool Plugins (`plugins/tools/`)

Provide tools the LLM can call during conversations (web search, EPIM, sandbox, etc.).

**Required interface** (`ToolPlugin` protocol in `aifred/lib/plugin_base.py`):

```python
# aifred/plugins/tools/my_plugin/__init__.py
from dataclasses import dataclass
from typing import Any

from ....lib.function_calling import Tool
from ....lib.plugin_base import PluginContext, load_tool_description, load_tool_parameters
from ....lib.security import TIER_READONLY

@dataclass
class MyPlugin:
    name: str = "my_plugin"  # MUST equal the folder name
    # No display_name/description attributes: both live in i18n.json (see Plugin i18n)

    def is_available(self) -> bool:
        """Check if this plugin can run (config, services, etc.)."""
        return True

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        """Return Tool instances for the LLM."""
        async def _execute(query: str) -> str:
            return f"Result for {query}"

        return [Tool(
            name="my_tool",
            tier=TIER_READONLY,  # REQUIRED: declare security tier
            # Text lives in prompts/tools/my_tool.txt (missing/empty file → RuntimeError)
            description=load_tool_description(__file__, "my_tool"),
            # Schema lives in prompts/tools/my_tool.params.json (missing/invalid → RuntimeError)
            parameters=load_tool_parameters(__file__, "my_tool"),
            executor=_execute,
        )]

    def get_prompt_instructions(self, lang: str, granted_tools: "set[str] | None" = None) -> str:
        """System-prompt instructions, built from prompts/<de|en>/ fragments."""
        from ....lib.plugin_base import load_plugin_instructions
        return load_plugin_instructions(self, lang, granted_tools)

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        """UI status text of the call: shown while the call runs, and kept afterwards as a small note at that place of the bubble. Empty = not owned."""
        return ""

# Module-level instance (discovered by registry)
plugin = MyPlugin()
```

**Key points:**
- Plugin is a directory `aifred/plugins/tools/<name>/` — see [Plugin Directory Layout](#plugin-directory-layout)
- Must expose a module-level `plugin` attribute; `plugin.name` must equal the folder name (the registry logs a warning otherwise, and the plugin is invisible in the Plugin Manager)
- **Name and description come from the plugin's own `i18n.json`** (`plugin_display_name`, `plugin_description`, both DE and EN) — see [Plugin i18n](#plugin-i18n)
- **Every Tool MUST declare a `tier`** using named constants from `security.py`
- `PluginContext` provides: `agent_id`, `lang`, `session_id`, `state`, `user_query`, `max_tier`, `source`, `llm_history`, `metadata` (channel-specific, e.g. the Telegram `chat_id`)
- Tool executors are async functions returning strings (JSON for errors)
- **No hardcoded LLM text:** tool descriptions come from `prompts/tools/<tool>.txt` via `load_tool_description()`, parameter schemas from `prompts/tools/<tool>.params.json` via `load_tool_parameters()`, prompt instructions from `prompts/<de|en>/` via `load_plugin_instructions()` — both files live inside the plugin directory
- `get_prompt_instructions()` receives `granted_tools` (the tool names enabled for the current agent, always a list, also an empty one; there is no "all") and returns only the instructions of those tools
- **Credentials via broker**, never via `os.environ` or `config.py`

### What a tool says of itself

The core knows no tool by name; what it has to know of a tool, the tool says itself through fields of `Tool`
(`aifred/lib/function_calling.py`):

| Field | Meaning |
|-------|---------|
| `tier` | Security tier (mandatory), see above |
| `read_only` | Changes nothing even above tier 0 (the tier rates the data, not the effect) |
| `owner_gated` | Only in the owner's context, whatever the tier |
| `outbound_channel` | The channel the tool sends on (empty: sends nothing) |
| `observes` | Looks anew each call (a camera, an event log): the same answer again is no loop |
| `transcript_without_result` | A sub-agent's transcript shows the call without the (bulky) result |
| `page_url_argument` | The argument that names the web page the tool fetches: the turn's sources block lists the fetch, a failed one too (example: `web_fetch` → `"url"`) |
| `checks_work` | Reads or tests work without changing it: the recensio's reviewer (censor) keeps exactly these tools (`ToolKit.for_checking`). Set in plugins on `execute_code`, `render_html`, `web_search`, `web_fetch`, `calculate`, `calculate_date`, `convert_units` and in the core on `read_file`, `search_in_file`, `list_files`, `describe_image`, `read_memory` |

## Plugin Directory Layout

Every plugin, tool and channel alike, is a Python package. The files the
existing plugins use (e.g. `tools/calculator/`, `tools/vigilantia/`,
`channels/telegram_channel/`):

```
aifred/plugins/tools/my_plugin/
    __init__.py            # Plugin code + module-level instance (required)
    i18n.json              # plugin_display_name + plugin_description, DE and EN (required)
    settings.json          # Non-secret settings (optional, written by the settings modal)
    prompts/
        tools/
            my_tool.txt    # Tool description for the model, English only
            my_tool.params.json  # JSON schema of the parameters, English only
        de/
            _intro.txt     # Plugin-wide instructions, shown once at least one tool is granted
            my_tool.txt    # Instructions shown only when my_tool is granted
            my_tool+other_tool.txt  # Shown only when BOTH tools are granted
        en/
            ...            # Same file names as de/
    tools.py, db.py, …     # Further modules as needed (e.g. epim, email_channel)
```

| File | Read by | Behaviour |
|------|---------|-----------|
| `prompts/tools/<tool>.txt` | `load_tool_description(__file__, "<tool>")` | Read fresh on every toolkit build; missing or empty file → `RuntimeError`, no fallback text. English only — the recipient is the model |
| `prompts/tools/<tool>.params.json` | `load_tool_parameters(__file__, "<tool>", enums=…, values=…)` | See [Tool Parameters](#tool-parameters-promptstoolsparamsjson) |
| `prompts/<de\|en>/*.txt` | `load_plugin_instructions(plugin, lang, granted_tools)` | File name = required tool(s), joined with `+` (AND); `_intro.txt` is prepended once at least one of the plugin's tools is granted. The same loader (`prompt_loader.load_tool_instructions`) reads the instructions of the core's document tools from `prompts/<de\|en>/document_tools/` |
| `i18n.json` | `plugin_display_name()`, `plugin_description()`, settings modal | See [Plugin i18n](#plugin-i18n) |
| `settings.json` | Channels: `BaseChannel.load_settings()` / `save_settings()`; tools: `load_plugin_settings(__file__)` / `save_plugin_settings(__file__, …)` | See [Credential Storage](#credential-storage-secrets-vs-settings) |

Larger plugins also split into sub-packages (e.g. `google_suite/` with
`calendar/`, `contacts/`, `drive/`, `tasks/`). Plugin-specific data files are
fine too (e.g. `bible/book_aliases/de.json`). Shared logic between plugins
belongs in `aifred/lib/`, never in an import from another plugin.

### Helper scripts and Bibliothek labels

A plugin brings its helper scripts (building a corpus, checking, re-indexing, measuring) in the `scripts/` of its own folder, not in the project's `scripts/` (examples: `bible/scripts/build_bible.py`, `judaica/scripts/download_judaica.py`, `audio_player/scripts/scan_loudness.py`). Run them by file path, e.g. `venv/bin/python aifred/plugins/tools/judaica/scripts/verify_judaica.py`.

A plugin brings its installation too (since Paket 8c, 02.12.2026): `requirements.txt` with the Python packages the core does not bring already, pinned (`name==version`; a second plugin needing the same package uses the same pin), `requirements-nodeps.txt` for packages installed last without their own dependency lists, and `install.sh` for system packages, containers of its own and checks. `scripts/setup-python.sh` installs every plugin's requirements together with the core's in one pip run, `scripts/install-all.sh` sources every `install.sh` in step 2g (with `PLUGIN_DIR`; it uses the installer's helpers `install_one`, `verify_step`, `warn_step`, `ask`, `docker_run` and does not `exit`); they are collected through `scripts/plugin-files.sh`. A container of its own is a compose project of its own in the plugin's folder (example: `research/searxng/`). A library without type stubs gets its ignore at its import in the plugin (`# type: ignore[import-untyped]`), not in `mypy.ini`. Guard: `tests/test_plugin_installation.py`.

If a plugin has documents of its own that the Bibliothek (`scripts/bibliothek_server.py`) shows in its hits, the labels of those corpora live in `source_labels.json` in the plugin's folder: an object with the list `patterns` of pairs `[start of the file name below data/documents/, label]`; the longest matching start wins (example: `bible/source_labels.json`, `["bibel/Luther/", "Bibel — Luther"]`). The Bibliothek collects the files of the plugins switched on only (`plugin_registry.files_of_tool_plugins_on`) and reads them anew for every answer; the core names no corpus.

What a plugin knows of the world (providers, services, protocols, devices, its display name as a channel) it names in `foreign_names.json` in its folder, a JSON list (example: `research/foreign_names.json` with `Brave`, `Tavily`, `SearXNG`, `r.jina.ai`). The guard `tests/test_core_names_no_plugin.py` checks that the core names none of them as a word of its own (case-sensitive) and that every name occurs in the plugin itself. No plain words ("Google", "email").

### Channel Plugins (`plugins/channels/`)

Receive and send messages via external services (email, Discord, Telegram, etc.).

Each channel plugin is a **self-contained directory**:

```
aifred/plugins/channels/my_channel/
    __init__.py     # Plugin code (BaseChannel subclass + module-level instance)
    i18n.json       # Name, description, credential labels (DE and EN, required)
    settings.json   # Auto-generated: non-secret settings (ports, hosts, etc.)
    prompts/tools/  # Descriptions of the channel's own tools (e.g. telegram_send.txt)
```

Code, texts and non-secret settings all live in the folder — nothing is
registered in the central UI translations (`aifred/lib/i18n/`). Only secret
fields (`is_secret=True`) are stored in `.env`.

**Required interface** (`BaseChannel` ABC in `aifred/lib/plugin_base.py`):

```python
from ....lib.plugin_base import BaseChannel, CredentialField
from ....lib.credential_broker import broker

class MyChannel(BaseChannel):
    # ── Identity (required) ──────────────────────────
    @property
    def name(self) -> str: return "my_channel"

    # Name and description: plugin_display_name / plugin_description in i18n.json

    @property
    def icon(self) -> str: return "message-circle"  # Lucide icon name

    # ── Credentials (required) ───────────────────────
    @property
    def credential_fields(self) -> list[CredentialField]:
        return [
            # Secrets → .env (is_password=True implies is_secret=True)
            CredentialField(env_key="MY_TOKEN", label_key="my_token_label", is_password=True),
            # Config → plugin settings.json (is_secret=False, the default)
            CredentialField(env_key="MY_PORT", label_key="my_port_label", placeholder="8080"),
        ]

    def is_configured(self) -> bool:
        return broker.is_set("my_channel", "token")

    def apply_credentials(self, values: dict[str, str]) -> None:
        broker.set_runtime("my_channel", "enabled", "true")
        broker.set_runtime("my_channel", "token", values.get("MY_TOKEN", ""))

    # ── Listener (required) ──────────────────────────
    async def listener_loop(self) -> None:
        """Long-running loop. Handle CancelledError for clean shutdown."""
        token = broker.get("my_channel", "token")  # Get credential at use time
        ...

    # ── Reply (required) ─────────────────────────────
    async def send_reply(self, outbound, original) -> None:
        """Send a reply to an incoming message.

        Important: agents produce Markdown. Run the text through
        `self.format_outbound(outbound.text)` before sending so the
        recipient sees a format their client can render — see below.
        """
        rendered = self.format_outbound(outbound.text)
        # ... use rendered["text"] (and rendered["html"] for email) ...

    # ── Context (required) ───────────────────────────
    def build_context(self, message) -> str:
        """Build LLM prompt context. Use prompts/ files, not hardcoded text."""
        from ....lib.plugin_base import load_plugin_prompt
        return load_plugin_prompt(__file__, "context/inbound", sender=message.sender, text=message.text)

    # ── Outbound formatting (optional override) ──────
    def format_outbound(self, text: str) -> dict[str, str]:
        """Convert agent Markdown into channel-specific format(s).

        Default behaviour (passthrough): return ``{"text": text}``.
        Override for channels whose recipients cannot render Markdown.
        Use the shared converters in ``aifred/lib/markdown_render.py``:
            * ``md_to_html(text)`` — full HTML (e.g. for email's text/html part)
            * ``md_to_plain(text)`` — Markdown markers stripped

        Conventions for the returned dict:
            * ``{"text": ...}``               — plain/rendered representation
            * ``{"text": ..., "html": ...}``  — email-style multipart
            * ``{"text": ..., "parse_mode": ...}`` — Telegram-style hint
        """
        # Discord example (markdown is native — no conversion):
        return {"text": text}

        # Email example (multipart/alternative):
        # from ....lib.markdown_render import md_to_html, md_to_plain
        # return {"text": md_to_plain(text), "html": md_to_html(text)}

        # Telegram/EPIM example (plain text, robust):
        # from ....lib.markdown_render import md_to_plain
        # return {"text": md_to_plain(text)}

    # ── Optional ─────────────────────────────────────
    def build_reply_metadata(self, message) -> dict:
        return {}

    def get_tools(self, ctx) -> list:
        """Optional: Tools this channel provides (e.g. discord_send)."""
        return []

# Module-level instance (discovered by registry)
MyChannel_instance = MyChannel()
```

**Key points:**
- Plugin lives in `aifred/plugins/channels/{name}_channel/` (`BaseChannel` derives the `settings.json` path from this folder name)
- Must expose a module-level `BaseChannel` instance (the registry picks up every `BaseChannel` instance in the module)
- `listener_loop()` must run indefinitely and handle `asyncio.CancelledError`
- `build_context()` loads the message's framing from the plugin's own folder (`prompts/<de|en>/context/inbound.txt`, `load_plugin_prompt`), not from the core tree `prompts/shared/`. If the channel does not answer the user (like AI-Connect answering another assistant), `situation(lang)` returns its own situation (`context/situation.txt`); `markdown_output = False` leaves out the formatting rules when the answer is spoken or delivered as plain text
- **Credentials via `broker.get()`**, never via `os.environ` or `config.py` globals
- `broker` resolves `(service, key)` to the env var `<SERVICE>_<KEY>`; add an entry to `credential_broker.py: _CREDENTIAL_MAP` only when the env var name differs from that
- Channel tools MUST use named tier constants (typically `TIER_COMMUNICATE`) and load their description via `load_tool_description(__file__, "<tool>")`
- Optional properties: `always_reply` (default `False`; `True` hides the Auto-Reply toggle) and `has_allowlist` (default `True`; `False` hides the allowlist row, e.g. FreeEcho.2)
- **Outbound formatting**: pipe `outbound.text` through `self.format_outbound()` in `send_reply()`. Agents produce Markdown — only Discord renders it natively. Email/Telegram/EPIM/etc. need conversion via `md_to_html` / `md_to_plain` from `aifred/lib/markdown_render.py`.

## Tool Parameters (`prompts/tools/*.params.json`)

The JSON schema of a tool's parameters lives, like its description, in the plugin
directory rather than in code: `prompts/tools/<tool>.params.json`. The parameter
descriptions are prompt material for the model (they steer how it fills the
arguments), so the file is English only.

`load_tool_parameters(__file__, "<tool>")` (`aifred/lib/plugin_base.py`) reads the
file fresh on every toolkit build — edit the file and the next turn picks it up. The
file holds an object schema (`"type": "object"`, `properties`, `required`). A tool
without parameters gets `{"type": "object", "properties": {}, "required": []}`.

What the code determines, it injects at load time instead of duplicating it in the file:

- `enums={"param": [...]}` — allowed values taken from the plugin's constants. The file marks the spot with `"enum": []`.
- `values={"name": value}` — replaces `{name}` placeholders in the file (e.g. a limit from the config inside a description).

Fail-loud, no fallback: a missing or invalid file, a schema that is not an object, a
placeholder or parameter the file does not know → `RuntimeError` at toolkit build.

**Adding a tool:**

1. Create `prompts/tools/<tool>.txt` (description) and `prompts/tools/<tool>.params.json` (schema).
2. In the plugin, register `Tool(..., description=load_tool_description(__file__, "<tool>"), parameters=load_tool_parameters(__file__, "<tool>"), ...)`.
3. The executor's argument names must match `properties`; `required` may only name described parameters.

`tests/test_tool_parameters.py` loads every `*.params.json` under `aifred/plugins/`
and checks that `required` names only described parameters and that the matching
`<tool>.txt` exists.

## Outbound Markdown Conversion

Agents in AIfred produce Markdown by default — fine for the browser UI and Discord (renders Markdown natively), but unreadable in email clients (`**bold**` shows as raw text), Telegram, EPIM and similar destinations.

The `BaseChannel.format_outbound(text) -> dict[str, str]` hook is the single seam where each channel decides how to render the agent's Markdown for its recipient. Defaults to passthrough (`{"text": text}`). Override when your channel needs conversion.

**Shared converters** (`aifred/lib/markdown_render.py`):

| Function | Purpose |
|----------|---------|
| `md_to_html(text)` | Full HTML rendering. Used by email for the `text/html` MIME part. Powered by mistune (CommonMark + GFM tables/strikethrough/task-lists). HTML embedded inside Markdown is auto-escaped (XSS-safe). |
| `md_to_plain(text)` | Strip Markdown markers, preserve content + structure (lists become `•`, links become `text (url)`, headings keep their text without `#`, fenced code keeps body without backticks). Tables are kept as-is — they remain legible in monospace. |

**Recipes by channel type:**

```python
# Channel that renders Markdown natively (Discord):
def format_outbound(self, text: str) -> dict[str, str]:
    return {"text": text}  # passthrough — default works too

# Channel that supports HTML alongside plain text (Email):
def format_outbound(self, text: str) -> dict[str, str]:
    from ....lib.markdown_render import md_to_html, md_to_plain
    return {"text": md_to_plain(text), "html": md_to_html(text)}

# Channel that wants robust plain text (Telegram, EPIM):
def format_outbound(self, text: str) -> dict[str, str]:
    from ....lib.markdown_render import md_to_plain
    return {"text": md_to_plain(text)}
```

In `send_reply()`, call `self.format_outbound(outbound.text)` and pass the appropriate field(s) to your transport (SMTP, REST API, etc.). Concrete overrides: see `email_channel/__init__.py` and `telegram_channel/__init__.py`; `discord_channel` uses the default passthrough.

**Why the dict return type?** Different channels need different sidecars: email needs both `text` and `html` for `multipart/alternative`, Telegram historically supported a `parse_mode` flag, future channels may need other hints. A dict keeps the interface flexible without a parameter explosion.

## Credential Storage: Secrets vs Settings

`CredentialField` has an `is_secret` flag that controls where values are stored:

| `is_secret` | Storage | Example |
|-------------|---------|---------|
| `True` | `.env` file + `os.environ` | Passwords, API keys, bot tokens |
| `False` (default) | Plugin's `settings.json` | Ports, hosts, paths, engine selections |

`is_password=True` automatically sets `is_secret=True`.

**At boot (channels):** when the registry discovers a channel it calls `load_settings_to_env()`, which copies the non-empty values of the channel's `settings.json` into `os.environ` (they take priority over `.env`), so `credential_broker` and `is_configured()` work seamlessly.

**Tool plugins** read their `settings.json` directly via `load_plugin_settings(__file__)` from `aifred/lib/plugin_base.py` (counterpart: `save_plugin_settings(__file__, settings)`).

**Tables:** a plugin that keeps a list of rows in a file of its own (not in `settings.json`) offers it as a table in its settings form through a `table_settings` property (`TableSetting` with `TableColumn`s from `plugin_base`). `load` returns the rows (one dict per row, by column key), `save` validates them, raises `Invalid` with the reason and writes the file; the form sends the tables with Save, and a refused row shows its reason and writes nothing else. `<label_key>` heads the table and `<label_key>_hint` explains it as visible text; both and the column headings come from the plugin's `i18n.json`. Example: the voice routes of the FreeEcho.2 channel (`voice_routes.py`).

**Password columns in tables:** A column declared `TableColumn(..., is_password=True)` behaves like a single password field. The plugin keeps the value itself (for instance in the credential broker); its `load` returns it in the row or `""`, but the core never sends it to the browser: in the view every password cell is empty, and `stored` (parallel to `rows`, per row the keys of the password columns that hold a password) tells the interface where to show "stored". On Save the core hands the rows to `save` unchanged: an empty password cell means "keep the stored one", a filled one is a new password. The core knows no row identity; the plugin matches the empty cell to its row itself (for instance by the row's name) and refuses with `Invalid` a row that has no password stored and sends none. A password must not appear in an `Invalid` message, a log line or any other output of the plugin.

**Number fields:** `CredentialField(number=NumberRange(minimum, maximum, integer=...))` makes a field a number field (`PORT_NUMBER` for a TCP port): the form shows it as `<input type="number">` with these bounds, and `save_form` refuses a value outside them (or no number at all) with 422 naming the field, before anything is written. Empty stays allowed (the plugin's default).

**Status lists:** what a plugin knows only at run time (the pucks connected right now) it reports through a `status_tables` property (`StatusTable` with `StatusColumn`s): `rows` returns the rows, `<label_key>` is the heading, `<label_key>_hint` the explanation and `<label_key>_empty` the text for no rows. The form shows the list read-only with a refresh button (`GET /plugins/{name}/status`); a cell is a string, a bool (yes/no) or, with `is_time=True`, an ISO time stamp shown in the viewer's local time. On a narrow screen (up to 760 px, like the rest of the interface) every row becomes a card with "column name: value" one below the other, so no column scrolls out of sight sideways; the plugin does nothing for it. Example: "Connected pucks" of the FreeEcho.2 channel.

## Plugin i18n

Every plugin, tool and channel alike, carries its own user-facing texts in its own `i18n.json`. Two keys are **required**, each in DE and EN:

| Key | Used by |
|-----|---------|
| `plugin_display_name` | Plugin list, tool pill groups, settings modal title, Message Hub channel label, sub-agent legend |
| `plugin_description` | Lightbulb in the plugin list, sub-agent legend (`delegate_task` → `agent`) |

They are read **only** through `plugin_display_name(plugin, lang)` and `plugin_description(plugin, lang)` in `aifred/lib/plugin_base.py`. A missing file, key or language raises a `RuntimeError` (no fallback text); `tests/test_plugin_i18n.py` checks every plugin package. Debug messages use `lang="en"`.

Credential labels and field explanations live in the same file:

```json
{
  "plugin_display_name": {
    "de": "Mein Plugin",
    "en": "My Plugin"
  },
  "plugin_description": {
    "de": "Was das Plugin kann, in ein bis zwei Sätzen.",
    "en": "What the plugin does, in one or two sentences."
  },
  "my_token_label": {
    "de": "API Token",
    "en": "API Token"
  },
  "my_port_label": {
    "de": "Server Port",
    "en": "Server Port"
  },
  "my_port_label_hint": {
    "de": "Port auf dem der Server lauscht.",
    "en": "Port the server listens on."
  }
}
```

**Convention:** A field's explanation is `{label_key}_hint` and is the only kind of explanation per field; there are no tooltip keys (a phone has no mouse-over). If at least one field has an explanation, the form shows a light bulb at the top: one tap shows the explanations of all fields as text under their fields, a second tap hides them (default: off, nothing is stored). The hints of tables and status lists (the table's own `{label_key}_hint`) stay visible at all times.

The Settings modal resolves credential labels, explanations and dropdown-option labels **only** from the plugin's own `i18n.json` (tool and channel plugins alike). A key the file does not contain is shown as written; a missing explanation stays empty (the field then has none). There is no fallback to the central UI translations — those live in the package `aifred/lib/i18n/` (`de.json`, `en.json`, `TranslationManager` in `__init__.py`) and are not meant for plugin texts.

Channel plugins additionally have `translate(key, lang="de")` (see below): it returns the entry for `lang`, otherwise the `de` entry, otherwise the key itself.

## BaseChannel Helper Methods

Every channel plugin inherits these from `BaseChannel`:

| Method | Description |
|--------|-------------|
| `load_settings()` | Read plugin's `settings.json` |
| `save_settings(dict)` | Write plugin's `settings.json` |
| `load_settings_to_env()` | Copy non-empty `settings.json` values into `os.environ` (called by the registry at discovery) |
| `load_i18n()` | Read plugin's `i18n.json` |
| `translate(key, lang="de")` | Translate a key using plugin's `i18n.json` (default language `de`, falls back to `de`, then to the key) |
| `format_outbound(text)` | Convert agent Markdown for the channel (default: passthrough) |
| `channel_log(msg, level="info")` | Log to log file + stderr (journalctl), mirrored into the browser debug console inside a `session_scope` |

Tool plugins use the module-level helpers from `aifred/lib/plugin_base.py` instead: `load_plugin_settings()`, `save_plugin_settings()`, `load_plugin_i18n()`, `load_tool_description()`, `load_tool_parameters()`, `load_plugin_instructions()`.

## What a Plugin Reports to the Core

The core imports no plugin and names none. What a plugin contributes to a place of the core it reports itself; the
core only asks (plugin → core is allowed, core → plugin is not). Atomic on purpose: a plugin that is missing or fails to
import reports nothing, and all its reports go with it (endpoints, upload folders, GPU items, hooks), logged, while the
core and the other plugins run on.

| Hook | Where | What for |
|------|-------|----------|
| `api` → `PluginApi(router, service_token=None, privacy=None)` | `BaseChannel` property (default `None`), an optional attribute of a tool plugin | The HTTP endpoints only this plugin serves (paths under `/api`). `api/app.mount_plugin_routers()` mounts every router, the plugin on or off: first the caller is checked, then the plugin's switch (channel: `require_channel_on`, tool plugin: `require_plugin_enabled`; 409 while off), then the endpoint runs. So whoever may not call it does not learn whether the plugin is on. `service_token`: the credential-broker service (`<SERVICE>_API_TOKEN`) whose `Authorization: Bearer` token every endpoint of the router takes instead of the login cookie (for callers outside the browser); the core checks it and lets exactly these endpoints (path and method) past the cookie gate, not another method on the same path, the plugin names its paths nowhere else. Without `service_token` the login cookie applies, as for every page. The mounting is a build step (`api.build_api()`, called by the server, `scripts/export_openapi.py` and the tests' conftest), not an import: the plugin imports its route module like any other. If the report fails, only this plugin's endpoints are missing, logged. Example: `POST /api/audio/announce` of the FreeEcho.2 channel (`announce_api.py`, token `announce`). `privacy`: a second router **for data protection only**: seeing what the plugin has stored about people and deleting it, nothing else. It is mounted before `router` and without the switch's check (so it answers while the plugin is off too, no 409), always behind the login cookie, never behind the `service_token`: the user can see and delete stored data at any time. Example: seeing Vigilantia's stored persons, events and pictures and deleting them (`GET /vigilantia/stored`, `GET /vigilantia/face/list`, `GET /vigilantia/face/{id}/details`, `GET /vigilantia/face/{id}/embeddings`, `GET /vigilantia/face/open`, `GET /vigilantia/casus/events`, `GET /vigilantia/casus/choices`, `GET /vigilantia/casus/events/{id}/film`, `GET /vigilantia/frame`, `DELETE /vigilantia/face/{id}`, `POST /vigilantia/face/delete`, `DELETE /vigilantia/face/embedding/{id}`, `DELETE /vigilantia/casus/events/{id}`, `POST /vigilantia/casus/events/delete`); what changes something without deleting it (rename, assign, dismiss) stays on the main router |
| `speaks_in_rooms` + `announce_rooms(target)` | `BaseChannel` (default `False`) | A channel whose announcements are spoken in rooms instead of sent to someone. `announce_rooms` returns the rooms of an announcement to `target` (empty or `*` = all, `@<group>` = a group, otherwise one room; only reachable ones, empty when none); `message_processor.resolve_announce_targets` and `announces_in_rooms` only ask this, Horarium and alerts then go through `announce_into_rooms` |
| `plays_recordings` + `play_recording(room, wav_path, label)` | `BaseChannel` (default `False`; requires `speaks_in_rooms`) | A channel that plays a finished recording (WAV file) in one of its rooms, not only a text. This is how a recording another channel made (the intercom message at the puck) also reaches these rooms without the two channels knowing each other: `message_processor.recording_rooms_of_other_channels(asking_channel)` returns (channel, room) of every other channel that is on, speaks in rooms and plays recordings; `play_recording_in_room(channel, room, wav_path, label)` checks that the channel is on and has the room (otherwise `Conflict` / `Missing`) and calls its `play_recording`. It fails loudly with the reason (camera not reachable …): a recording that does not run does not count as sent. The channel serialises what its rooms need itself (Portal: one announcement at a time per door, together with `send_reply`) |
| `side_channels` → `SideChannel(name, emoji, label_key)` | `BaseChannel` property (default `[]`), optional attribute of a tool plugin | Chats the plugin keeps under a channel name of their own that is no channel (no listener, no replies), e.g. the "Durchsagen" (intercom) chat of the FreeEcho.2 channel, or the chat a tool plugin's alerts land in (an alert's `producer` is the channel of its session; example: the "Vigilantia" chat with 📷). The session list and the bubbles show it with `emoji` and the text of `label_key` from the plugin's `i18n.json`, whether the plugin is on or off; with the plugin missing, the session stands under the channel name without an emoji. The core keeps only the emojis of its own channels (`NON_PLUGIN_CHANNEL_EMOJIS`: Horarium, webhook, inject) |
| `audio_output` → `AudioOutputChannel` | `BaseChannel` property (default `None`) | The audio sink of a channel with speakers of its own: targets `<name>:<room>` for whoever plays (the interface: `lib/audio_channels/base.py` with `ResolvedSource`, the track a sink gets; `target_for(ctx)` names the target the sink is for a request, e.g. the room it came from, so whoever plays knows no channel by name). The core plays nothing itself and asks the channels on every call (`audio_channels.channel_sinks()` through `plugin_registry.on_channels()`): with the main switch off no target of the channel resolves, none is offered, switching the player off does not reach it; there is nothing to register or unregister. A tool plugin that plays (the player) takes these sinks beside its own. The plugin's own paths (reply, announcements, commands from the device) take the sink directly, not through the core. Shared PCM building blocks (format 48 kHz mono int16, frame size, silence, the growing `TTSBuffer` that `speech_synthesis` fills) live in the core in `lib/pcm_buffer.py`. Example: `FreeEchoChannel.audio_output` → `freeecho2_channel/audio_channel.AUDIO_CHANNEL` |
| `media_library` → `MediaLibrary` | Tool plugin attribute (optional) | The library media are played from, offered by the core to the channels (`lib/media_library.media_library()`; only the plugin that is on and available): `track_progress`, `track_completed`, `set_last_position`, `resume_last(target_id, ctx, pre_roll_sec)` → `ResumeResult` (with the case `nothing_unfinished` of its own). A channel's sink reports there where a track stands, the channel's command to go on resumes there; off or missing, the core returns `None` and the channel gets nothing; two plugins reporting one is an error. The way one plugin reaches another without importing it. Example: the player's `library.py` |
| `on_startup()` (async) | Tool plugin (optional) | What the plugin does once when the server starts: `plugin_background.start_up_plugins` awaits every tool plugin in turn after the background parts started and before the first request, on or off (off, the plugin itself decides to start nothing); a failure is logged and the others' hooks and the server still run. Example: Vigilantia starts the background watch of the cameras with `auto_start` (off or disarmed: only a log line) |
| `on_shutdown()` (async) | Tool plugin (optional) | What the plugin closes when the server ends (a login at a device): `plugin_background.shut_down_plugins` awaits every tool plugin in turn after the Message Hub stopped, on or off (what it opened while on can outlive its switch); a failure is logged and the others' hooks still run. Example: Vigilantia ends every watch and logs the camera clients out |
| `file_areas` → `{name: FileArea}` | Tool plugin attribute (optional) | Areas of the file requester the plugin brings (`/api/files/{area}`); `lib/file_areas.file_area` asks every tool plugin, on or off, and answers 409 while the owner is off; a name of two plugins or one of the core's (`voices`, `documents`, `chat-output-…`, `source-…`) is an error. Example: the player's `audio` (the sources' sandbox) |
| `tool_bubble(tool_name, result)` → `ToolBubble \| None` | Tool plugin (optional) | What one result of its own tool adds to the bubble (`lib/bubble.ToolBubble`): `artifacts` (bubble artifacts, e.g. the gallery `vision_images` or the film `vision_film`, at the point of the turn where the tool ran; each picture once per turn), `image_descriptions` (URL → label, text: one `<image_descriptions>` block over the pictures and films the answer actually shows) and `debug_lines` (lines for the debug console). `None` for a tool not its own. `llm_pipeline` asks every tool plugin that is on at each `tool_result`; of a result the core reads only its own protocol: `function_calling.SILENT_REPLY` (`"silent_reply": true` = the tool already answered by acting, e.g. started playback; a channel then says nothing more) and the error form `{"error": …}`. Example: `plugins/tools/vigilantia/bubble.py` (photo, burst, film, VLM description with its footer, event descriptions) |
| `upload_folders` → `[UploadFolder]` | Tool plugin attribute (optional) | Folders the plugin serves under `/_upload/` (`lib/upload_files.py`: URL path, folder, route name, login needed). `upload_files.mount_upload_folders` mounts them, on or off, when the server app is built, like the core's folders, before the first request; the same report feeds the path tables of `vision_utils` (path ↔ URL; a plugin's folder is system-wide, not per session) and the cleanup of a session: `session_parent` = a folder with a subfolder per session that goes with the session's chat; `sendable` = a channel's send tool may attach its files; `thumbnails` = small pictures a message's gallery puts side by side in one paragraph; `films` = a chat bubble plays its films (`.mp4`) where its text names them (on or off, `GET /plugins` → `film_folders`). A URL path or route name of the core's or another plugin's is an error. Example: Vigilantia's `/_upload/vigilantia` and `/_upload/face_crops` |
| `gpu_release_items` → `{name: GpuReleaseItem}` | Tool plugin attribute (optional) | What of the plugin can hold a graphics card, as an item of the release API for GPU-Orc (`GET /api/gpu/holders`, `POST /api/gpu/release`, token `GPU_RELEASE_API_TOKEN`): `holders()` names what it holds on the cards right now (starting nothing), `release(force=, reason=)` ends it and proves the card free (`GpuReleaseResult`); both block and run in a thread. `lib/gpu_release.gpu_release_items` asks every tool plugin, on or off (one switched off can still hold a card); a name of two plugins is an error. Example: Vigilantia's `face-worker` |
| `needs_image_model` | Tool plugin attribute (optional, default `False`) | Whether the plugin, while it is on, needs the image model at any moment (a tool looks at a camera in the middle of an answer). The core then holds the image model's space on the cards (`lib/image_model.space_held`: the core setting `image_model.reserve` or a plugin that is on with this need; the calibration then picks the `-vlm-<key>` variants, "Always loaded" loads). A plugin that is off does not count; the settings name the plugins that hold the space. How the image model stays (mode, host, keep-alive, context) is a setting of the core, not the plugin's. Example: Vigilantia |
| `separate_document_folders` → `tuple[str, ...]` | Tool plugin attribute (optional) | Folders of the documents folder that only the plugin's own tools search (a corpus of its own): `search_documents` without a folder leaves them out with their sub-folders, one naming the folder searches it (`document_store.separate_document_folders`, on or off; a plugin switched off thus still keeps its corpus out of the general search, a missing one does not). A folder two plugins report is an error that stops the server's start (`create_app`). Since Paket 6a (2026-12-01) instead of a list in the core. Example: `bible` reports `bibel`, `judaica` reports `judaica` |
| `background_parts() -> dict[str, BackgroundPart]`, `on_switched_off()` / `on_switched_on()` | Tool plugin (optional) | What the plugin keeps running in the background exactly while it is on (`lib/plugin_background.sync_background_parts`, at start and after every switch), and what it has to do at the switch itself (e.g. stop playback). Details: [Enabling / disabling](#enabling--disabling) |
| `document_source` → `DocumentSource \| None`, `document_source_key` | Tool plugin attribute (optional) | A further source of the documents page beside the local documents folder (`lib/document_sources.py`; `None` while the module is off). `document_source_key` is its stable key; in the file requester it appears as the area `source-<key>`. Examples: the files of Nextcloud, Google Drive |
| `address_book` → `AddressBook \| None` | Tool plugin attribute (optional) | The owner's address book (`lib/address_books.AddressBook`: `knows_mail_address(address)`; `None` while the module is off). The core asks it whether a mail address belongs to a contact (`address_books.known_mail_address`: email and Horarium tools). Example: the contacts of Nextcloud |
| `groupware` → `Groupware \| None` | Tool plugin attribute (optional) | The server with the owner's appointments, contacts and tasks (`lib/groupware.Groupware`: `events`, `contacts`, `tasks` give rows of the search with an `id`, `delete_event`, `delete_contact`, `delete_task` delete one of them; `None` while it is not set up). The core offers it (`groupware.groupware()` through `plugin_registry.offered_by_one_tool_plugin`, the same helper as `media_library`; only the plugin that is on and available); off or missing, it gives `None`, and two plugins reporting one are an error. Who asks: a plugin that keeps the same entries in a program of its own and carries its deletions over (the EPIM background part `epim_deletion_sync`). Example: the store of Nextcloud |
| `oauth_provider` → `OAuthProvider` | Tool plugin attribute (optional) | The sign-in provider (OAuth) the plugin brings (`lib/oauth/broker.py`; the core knows none of its own). The plugin's settings window then offers to connect and disconnect (`plugin_admin.oauth_link`, `oauth_disconnect`), its tools get their token with `oauth_broker.get_token(provider)`. Example: Google (`google_suite/oauth.py`) |
| `aggregated_scopes() -> list[str]`, `oauth_grant_current(granted) -> bool` | Tool plugin (optional, together with `oauth_provider`) | The rights a sign-in asks for, and whether the rights granted suffice for the plugin's settings (without `oauth_grant_current` any sign-in does). Example: `google_suite` (the rights of the services switched on) |
| `reading_proxy_hosts` → `tuple[str, ...]` | Tool plugin attribute (optional) | Hosts of a reading proxy the plugin's tools fetch pages through (`https://<host>/<address>` reads the page `<address>`). The core counts such an address as the page it stands for (`url_utils.strip_reader_proxy`, on or off). Example: `research` |
| `default_tier` | `BaseChannel` attribute (default `TIER_COMMUNICATE`) | The highest tool tier of a message on this channel unless the user sets another one in the Plugin Manager (`security.default_tier`). The core knows only the tiers of its own sources (`DEFAULT_TIER_BY_CORE_SOURCE`: browser, scheduler, webhook). Example: AI-Connect `TIER_READONLY` |
| `default_rate_limit` | `BaseChannel` attribute (default `0` = unlimited) | Tool calls per window (`SECURITY_RATE_LIMIT_WINDOW_SEC`) for this channel (`security.rate_limit`). Overridable in `.env` as `SECURITY_RATE_LIMIT_<NAME>`, named alike for every channel |
| `is_owner(sender, metadata) -> bool` | `BaseChannel` (default: nobody) | Whether the message comes from the owner: lifts the tier to at least `OWNER_TIER` and gives the trust label `owner` (`security._is_owner`, `resolve_tier_for_sender`, `resolve_trust_label`). Only what the channel can verify counts, never a name a sender chooses: e-mail the SPF/DKIM/DMARC verdict `pass` plus the first allowlist entry, Telegram `metadata["user_id"]`, Discord `metadata["author_id"]` (each the first allowlist entry), FreeEcho.2 a puck signed in with its token |
| `verified_senders` | `BaseChannel` attribute (default `False`) | Whether every sender that reaches the channel is one the owner admitted by a mark the sender cannot choose (a numeric id on an allowlist that fails closed; a device in the house signed in by token). `security.senders_verified(source)` answers with it; for the core's own source (`VERIFIED_CORE_SOURCES`: the browser) the core decides. Per channel, not per message: on a channel where a sender can pass for another (a mail's From), not even the owner's message counts. A plugin asks it before it offers what only the owner's own may see. Example: Telegram, Discord and FreeEcho.2 `True`; Vigilantia offers its camera tools only there |
| `recipient_from_mapping(entry) -> str` | `BaseChannel` (default: first id under the channel's name) | Where an autonomous send (a job's result, an alert) to a user goes, from their entry in `user_mapping.json`; empty when they have none on this channel. The e-mail channel takes `email_out` first (`message_processor._resolve_channel_recipient`) |
| `fallback_recipient() -> str` | `BaseChannel` (default empty) | The target of an autonomous send when nobody is named and `user_mapping.json` knows nobody on this channel: for e-mail and Telegram the first allowlist entry, for Discord the first watched channel (`channel_ids`); empty means nothing is sent |
| `VoiceRoute(name, label)` | `lib/routing_table.py` | A voice route: a wake word whose words go to an outside service. The channel hands it to `open_routed_session`, `session_for_channel`, `record_autonomous_turn`, `announce_into_rooms` and `record_routed_voice_turn`; `name` is the route's key (`channel_route_key`), `label` the readable name of the service (title of the session, sender). The core reads no route table |
| `metadata["calibration_gate"]` | `send_reply` | During a GPU calibration `process_inbound` sends every channel a refusal with this marker. A channel that would speak the answer gives its own sign instead (the FreeEcho.2 channel a local tone), since speech output would take the GPU |
| `UserError(key, catalog=<plugin folder>, …)` | `lib/user_error.py` | A refusal of the plugin's own (`Invalid`, `Missing` …): the text `error_<key>` is in the plugin's `i18n.json`, not in the core's texts. The API and `message(lang)` read it there (`plugin_i18n_text`) |

A plugin reads its own texts with `plugin_text(<plugin folder>, key, lang=None, count=None, **values)` of
`plugin_base` from its `i18n.json`, not with the core's `t()`: placeholders are filled, with `count` the plural rule of
`t()` holds (`<key>_plural` for any number but one, `i18n.plural_key`). `lang` is taken as `t()` takes it
(`TranslationManager.resolve_lang`): without one the interface's language, `auto` as German, an unknown one as the
default language. No text or language helpers of their own in plugins.

## Alerts to the channels (alert bus)

An alert a plugin sends to the channels on its own (a camera sees someone, a device reports a fault) goes to the
core's alert bus: `alert_bus.get_default_dispatcher().emit(AlertEvent(...))`. The rules in `data/alert_rules.json`
decide where it goes; the core reads only the alert's neutral fields: `producer`, `category`, `source_id`,
`severity`, `title`, `body`, `dedup_key`, `attachments` (a list of `envelope.Attachment(path, label)`: the files in
display order, each with the label the plugin gives it), `media_gallery` (picture URLs for the session), `describe`
(optional: an own describer `async () -> str | None`, which the bus asks only when a rule wants a description and
whose failure costs only the description), `session_key`, `session_title`, `timestamp`. What only the plugin knows
(which cluster, which lens, where the description is written back) goes into its attachments and its describer, not
into the core. In detail: [Proactive alerts](../architecture/proactive-alerts.md). Example: `plugins/tools/vigilantia/vision_alerts.py`
(Vigilantia).

A channel gets the attachments as `outbound.attachments` in `send_reply`: it sends what its service carries (Telegram
several as an album, Discord one picture) and shows, where it names a file, its `label`; it reads nowhere where a file
comes from.

## A plugin's interface (`frontend/`)

A tool plugin brings its parts of the interface in its own folder; the core names no plugin and shows or hides nothing
by a list of names. `frontend/src/lib/pluginFrontends.ts` gathers every file
`aifred/plugins/tools/<name>/frontend/plugin.ts` at build time (`import.meta.glob`); the folder's name is the plugin's
name. Everything a plugin reports appears only while it is on (`stores/plugins.ts`) and follows the switch at once.

```ts
// aifred/plugins/tools/<name>/frontend/plugin.ts
import type { PluginFrontend } from "@core/lib/pluginFrontends";
import Row from "./Row.vue";

const frontend: PluginFrontend = {
  // parts for named places of the core's pages (<PluginSlot name="…">)
  slots: { "audio-voice-rows": Row },
  // pages of its own: route and menu entry (after = path of the core entry before it; without it, last)
  pages: [{ path: "/<page>", component: () => import("./Page.vue"), menu: { icon: SomeIcon, label: "<name>.nav", after: "/documents" } }],
};
export default frontend;
```

- **Places:** their names are the type `SlotName` in `pluginFrontends.ts`, so `vue-tsc` catches a mistyped one. A
  core page puts `<PluginSlot name="…" …>` where the parts go; the place's attributes reach every part.
  The page styles the parts by its classes. So far: `audio-voice-rows` (rows `<tr>` of the voice table on the Audio
  page; props `engine` = the engine shown, `call` = shows a refusal as the page's notice
  without clearing one the page set; an answer that arrives only after the engine changed or the part left must not
  be written any more;
  classes `who`, `apart` for the thicker separating line), `audio-voice-hints` (hints `<p class="hint">` below the
  table), `audio-sections` (a `<section>` of its own at the end of the Audio page, styled like the page's cards; e.g.
  the player's sources), `chat-toolbar` (controls at the right end of the chat's toolbar below the input, all together in one box
  `plugin-tools`, side by side with a gap), `chat-toolbar-help` (rows `<dt>` and `<dd>` at the end of the chat's
  help, explaining what the plugin puts into the toolbar) and `model-lifecycle-sections` (per model the plugin loads, a section
  `LifecycleSection` from `@core/components/help/LifecycleSection.vue` with `numbered`, before the core's models in the
  help on the models' lifecycle; the help numbers the titles itself). Example for all three:
  Vigilantia (`plugins/tools/vigilantia/frontend/`).
- **Pages:** the route carries the plugin in `meta.plugin`; the menu and `PluginGate` show it only while it is on.
  `after` names only a core entry (never another plugin's). A path a core route or another plugin already holds is an
  error, and so is a `plugin.ts` without its default export. Instead of `component` a page may have sub-pages
  (`children`, one address per tab, `#/<page>/<tab>`) with `redirect` to the one the page's own address leads to.
  `whileOff` is a part that stays below `PluginGate`'s hint while the plugin is off, and belongs to data protection
  only: seeing and deleting stored data about people (CLAUDE.md, "Off means off"; example: Vigilantia's
  `VisionStored.vue`).
- **Colours:** colours of its own the plugin brings as `theme.json` in its folder (name → CSS colour in the form of the
  core's: `#rrggbb` or `rgba(…)`). `GET /api/app/theme.css` hands them out, on or off, as `--<plugin>-<name>`
  (underscores as hyphens), beside the core's colours, whose only source stays `aifred/theme.py`; the plugin's code holds
  no colour value, only `var(--<plugin>-<name>)`. A broken file leaves out only this plugin's colours, with an error
  line in the log (`tests/test_app_shell.py`). Example: the zone mask's colours of Vigilantia
  (`--vigilantia-zone-ignore` …).
- **Helps:** a help of its own the plugin reports as a `PluginHelp` (`@core/components/help/topics`: `title`,
  `tooltip`, `body` = the component with the text) and hands it to the core's button, `<HelpButton :topic="…" />`;
  the core's dialog shows it, and a link in it (`inject(OPEN_HELP)`) leads on to a core topic.
- **Films:** they do not belong in `plugin.ts`. A folder of the plugin with films carries `UploadFolder(…, films=True)`
  in its `upload_folders` on the server; the server hands out the URL paths of such folders with the plugins' overview
  (`GET /plugins` → `film_folders`, `upload_files.film_folders`), `stores/plugins.ts` puts them into
  `lib/filmFolders.ts`. A film (`.mp4`) in one of them that a bubble's text names as a link or a path plays there
  (`lib/markdown.ts`, the path resolved like every link: `..` leads nowhere else); without a folder named no text is a
  film. The one exception to "only while the plugin is on": like the folders themselves this holds whether the plugin
  is on or off, since it only concerns how a text already written looks.
- **Texts:** the plugin's `i18n.json` is the only source. `GET /api/app/i18n/{lang}` hands out every text of a tool
  plugin as `<plugin>.<key>` beside the core's texts; in the frontend `t("<name>.<key>")`. No core key has a dot (a test
  checks it), so no plugin text can hide a core text; between plugins the name keeps them apart. A text the core's
  pages use too (e.g. `delete_all`, `dialog_close`) the plugin reads by the core's key instead of a copy (Plugin → core
  is allowed); another plugin's texts never. `tests/test_plugin_i18n.py` checks every key, also those in tables
  (`label: "<name>.…"`, `tip: …`) and those built at run time (`` t(`<name>.badge_${kind}`) `` as a prefix), and for
  `tCount` the plural too. The texts are read
  once per language. If a plugin's file is broken (no JSON, a language missing, an empty text), only that plugin's
  texts are left out, with an error line in the log; `tests/test_plugin_i18n.py` finds it at test time already.
- **Imports:** core modules as `@core/…` (e.g. `@core/api/client`, `@core/i18n`), packages (vue, lucide-vue-next …) as
  usual; Vite (plugin `plugin-packages`) and `tsconfig.json` (`paths`) resolve them from `frontend/`. The types of the
  plugin's own endpoints come from the generated schema (`@core/api/schema`), since its router is in the API's
  description.
- **Tests:** `*.test.ts` in the plugin's `frontend/` folder; `npm test` finds them.

Examples: the narrator (`plugins/tools/narrator/frontend/`, places only), Vigilantia
(`plugins/tools/vigilantia/frontend/`, a page with tabs, the data protection part, helps, places at the chat).

## Debug Messages

Use the centralized Debug Bus. Works in all contexts (browser, hub, standalone):

```python
from aifred.lib.debug_bus import debug

debug("Searching...")
debug("Found 5 results")
```

Messages automatically go to:
- Log file (`data/logs/aifred_debug.log`) — always in the service (only the service start creates it afresh; a script that imports the lib at most appends, and with `AIFRED_CLI_MODE` it writes nothing at all)
- Browser debug console — if browser session is active
- Session file — if `session_scope` is active (Hub path)

## Enabling / Disabling

Plugins are managed via the **Plugin Manager** (Settings > Plugin Manager > gear icon).

### Channel Plugins vs Tool Plugins — Different Toggle Behavior

**Channel plugins** (Email, Discord) have toggles that apply **immediately**:
- The main toggle enables/disables the entire channel (tools + listener)
- Sub-toggles control the background listener (Monitor) and Auto-Reply
- Changes take effect instantly because they start/stop running background workers
- State is stored in AIfred's `data/settings.json` (`channel_toggles`)

**Tool plugins** (Calculator, Narrator, EPIM, etc.) have toggles that apply **immediately**:
- Switching off puts an empty `.disabled` file into the plugin's folder; the registry then does not load the plugin
- Switching on removes the marker; a plugin without a marker is on, so a new plugin needs nothing
- Off means off: what belongs to the plugin alone stops with it, at once and likewise at the service start. The plugin names its background parts itself: optional `background_parts() -> dict[str, BackgroundPart]` (name -> coroutine factory; `in_hub=True` runs in the Message Hub's thread, otherwise on the server's loop), optional `async on_switched_off()` (runs while the plugin is still loaded, e.g. to end playback) and `on_switched_on()`. The one exception, **for data protection only**: a part with `privacy=True` runs while the plugin is off too, and it may only delete stored data past its retention (example: Vigilantia's nightly garbage collection `vision_gc`; what else it does, the describing, checks the switch itself). One place, `lib/plugin_background.py`, brings the running parts in line with the state; endpoints that belong to the plugin alone are reported by it as `api` (see "What a plugin reports to the core") and answer 409 while it is off, except its `privacy` endpoints (seeing and deleting stored data)
- The code always stays where it is under `tools/` or `channels/`: the marker is gitignored and applies to this machine only, and the plugin's tests run while it is switched off
- The modules stay loaded across a switch (the registry only forgets its lists of plugins): what the plugin keeps running (playback, watching, a worker process on a card, a camera login), it ends itself in `on_switched_off`, otherwise it goes on. New code of a plugin takes effect after a restart of the server. Example: Vigilantia disarms the eye, ends every watch, stops a running describing run, logs out of the cameras and ends the face worker (on the CPU too; the same way as the GPU release)

### Channel Sub-Toggles

Channels with `always_reply = False` (e.g. Email) show additional sub-toggles:
- **Monitor**: Start/stop the background listener (IMAP IDLE, etc.)
- **Auto-Reply**: Automatically send LLM responses back via the channel

Channels with `always_reply = True` (e.g. Discord) only show the main toggle.

## File Structure

```
aifred/
├── lib/
│   ├── plugin_base.py         # Interfaces (BaseChannel, ToolPlugin, PluginContext, CredentialField)
│   │                          # + helpers (load_tool_description, load_plugin_instructions, plugin i18n/settings)
│   ├── plugin_registry.py     # Discovery, enable/disable, list
│   ├── security.py            # Tier constants, filter, sanitize, audit
│   ├── credential_broker.py   # Centralized credential management
│   ├── debug_bus.py           # debug(), session_scope, flush
│   ├── function_calling.py    # Tool, ToolKit classes
│   ├── markdown_render.py     # md_to_html, md_to_plain (outbound formatting)
│   └── i18n/                  # Central UI translations (de.json, en.json, __init__.py) — not for plugin texts
└── plugins/
    ├── channels/              # every channel: __init__.py, i18n.json, settings.json, prompts/tools/, prompts/<lang>/context/
    │   ├── ai_connect_channel/ # AI-Connect participant (ai_connect_peer_send, _list, _history; client.py)
    │   ├── discord_channel/   # Discord bot (+ discord_send)
    │   ├── email_channel/     # IMAP IDLE + SMTP (+ email tools; client.py, config.py, tools.py)
    │   ├── freeecho2_channel/ # FreeEcho.2 speakers via WebSocket (+ freeecho2_announce)
    │   ├── portal_channel/    # Front-door camera: speaking over the backchannel of its RTSP server (backchannel.py)
    │   └── telegram_channel/  # Telegram bot (+ telegram_send)
    └── tools/                 # every tool: __init__.py, i18n.json, prompts/ (settings.json where needed)
        ├── audio_player/      # Local audio files and internet streams (sinks, index, positions, api.py, frontend/)
        ├── bible/             # Bible passage lookup and search
        ├── calculator/        # calculate, calculate_date, convert_units
        ├── epim/              # EPIM appointments, contacts, notes, tasks (db.py, tools.py, firebird.py)
        ├── google_suite/      # Google Calendar, Contacts, Tasks, Drive (sub-packages per service)
        ├── judaica/           # Jewish source corpus lookup and search
        ├── mcp_client/        # External MCP servers as tools (servers.json in the plugin folder)
        ├── narrator/          # Narrates text files into an audio file
        ├── nextcloud/         # Nextcloud: appointments, tasks, contacts, notes, files (dav.py, tools.py, file_tools.py)
        ├── part_check/        # measure_part (STEP/STL print parts; measure_worker.py runs in a child process)
        ├── printer/           # print_file, printer_status (CUPS)
        ├── research/          # web_search, web_fetch; the pipeline (pipeline.py, search, ranking, scraper, config.py, prompts/<lang>/notes/)
        ├── sandbox/           # execute_code, render_html (execution.py: bubblewrap, browser_render.py, config.py)
        ├── subagent/          # delegate_task, run_task_plan (the run itself is core: lib/task_run.py)
        ├── system_monitor/    # system_status (CPU, RAM, VRAM, disks, …)
        ├── translator/        # DeepL translate, translate_file
        └── vigilantia/        # cameras: snapshots, scene descriptions, watches (api/, config.py, frame_sources/, vision_filters/, prompts/<lang>/camera/)
```
