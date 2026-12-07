"""Base classes for the AIfred plugin system.

Two plugin types:
- ToolPlugin: Provides tools the LLM can call (search, a calendar, running code, ...)
- BaseChannel: Receives/sends messages via external services (mail, chat services, ...)

Both are discovered automatically from aifred/plugins/tools/ and
aifred/plugins/channels/ by the unified registry.
"""

from __future__ import annotations

import re
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from .security import TIER_COMMUNICATE

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine
    from pathlib import Path

    from fastapi import APIRouter

    from ..lib.audio_channels.base import AudioOutputChannel
    from ..lib.envelope import InboundMessage, OutboundMessage
    from ..lib.function_calling import Tool
    from ..lib.logging_utils import LogCategory


def load_plugin_instructions(plugin: Any, lang: str, granted_tools: set[str]) -> str:
    """Die Prompt-Anleitung eines Plugins aus den atomaren Fragment-Dateien in seinem Ordner
    (``<plugin_dir>/prompts/<de|en>/``), nur für die freigeschalteten Tools: Aufbau und Regeln bei
    :func:`prompt_loader.load_tool_instructions`, derselbe Lader wie für die Werkzeuge des Kerns.
    ``_intro.txt`` kommt, sobald der Agent mindestens ein Tool des Plugins hat.
    """
    import inspect
    from pathlib import Path

    from .prompt_loader import load_tool_instructions

    prompts_dir = Path(inspect.getfile(plugin.__class__)).parent / "prompts"
    return load_tool_instructions(prompts_dir, lang, granted_tools, lambda: _plugin_tool_names(plugin))


def load_plugin_prompt(plugin_file: str | Path, name: str, lang: str | None = None, **placeholders: Any) -> str:
    """A prompt the plugin itself builds (not a tool instruction): ``<plugin_dir>/prompts/<lang>/<name>.txt`` with
    the standard placeholders and ``placeholders`` filled in (prompt_loader.fill_prompt). ``name`` lies in a
    subfolder (``context/inbound``: a channel's frame of an incoming message), apart from the tool fragments
    load_plugin_instructions reads. ``lang`` None: the turn's language.

    Raises:
        FileNotFoundError: the plugin has no such prompt in the language
    """
    from pathlib import Path

    from .prompt_loader import fill_prompt, prompt_language

    lang = lang or prompt_language()
    return fill_prompt(Path(plugin_file).resolve().parent / "prompts" / lang / f"{name}.txt", lang, **placeholders)


def load_tool_description(plugin_file: str | Path, tool_name: str) -> str:
    """Tool-Description aus ``<plugin_dir>/prompts/tools/<tool_name>.txt``.

    Descriptions sind Prompt-Engineering-Material — sie steuern, WANN und
    WIE das Modell ein Tool ruft — und leben deshalb als editierbare
    Textdatei beim Plugin statt hartcodiert im ``Tool(...)``-Aufruf
    (gleiche Grundregel wie bei :func:`load_plugin_instructions`). Nur
    Englisch: Empfänger ist das Modell, nicht der User. Wird bei jedem
    Toolkit-Build frisch gelesen — Datei editieren + nächster Turn reicht.

    Fail-loud: fehlende oder leere Datei → RuntimeError beim Toolkit-Build.
    Bewusst KEIN Fallback auf einen eingebauten Text — sonst gäbe es zwei
    Wahrheiten.

    Args:
        plugin_file: ``__file__`` des Plugin-Moduls — oder ein Verzeichnis,
            unter dem ``prompts/tools/`` liegt (Toolsets aus aifred/lib wie die
            Gedächtnis-Tools: ``PROJECT_ROOT``).
        tool_name: Tool-Name = Dateiname ohne ``.txt``.
    """
    from pathlib import Path
    base = Path(plugin_file)
    if base.is_file():
        base = base.parent
    path = base / "prompts" / "tools" / f"{tool_name}.txt"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as e:
        raise RuntimeError(f"tool description file missing: {path}") from e
    if not text:
        raise RuntimeError(f"tool description file is empty: {path}")
    return text


def load_tool_parameters(
    plugin_file: str | Path,
    tool_name: str,
    *,
    enums: dict[str, list[Any]] | None = None,
    values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """JSON-Schema der Tool-Parameter aus
    ``<plugin_dir>/prompts/tools/<tool_name>.params.json``.

    Die Beschreibungen der Parameter sind wie die Tool-Description
    Prompt-Material für das Modell und gehören deshalb neben
    :func:`load_tool_description` in die Plugin-Prompts, nicht in den Code.
    Nur Englisch, bei jedem Toolkit-Build frisch gelesen.

    Was der Code bestimmt, setzt er ein, statt es in der Datei zu doppeln:
    ``enums`` = erlaubte Werte je Parameter (aus den Konstanten des Plugins;
    die Datei markiert die Stelle mit ``"enum": []``), ``values`` =
    ``{name}``-Platzhalter in den Beschreibungen (z. B. Grenzwerte aus der
    Config).

    Fail-loud: fehlende Datei, kein JSON-Objekt, ein Platzhalter oder
    Parameter, den die Datei nicht kennt → RuntimeError beim Toolkit-Build,
    kein eingebauter Ersatz.
    """
    import json
    from pathlib import Path
    base = Path(plugin_file)
    if base.is_file():
        base = base.parent
    path = base / "prompts" / "tools" / f"{tool_name}.params.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        raise RuntimeError(f"tool parameter file missing or invalid: {path}") from e
    for key, value in (values or {}).items():
        placeholder = "{" + key + "}"
        if placeholder not in raw:
            raise RuntimeError(f"placeholder {placeholder} not in {path}")
        raw = raw.replace(placeholder, str(value))
    try:
        schema = json.loads(raw)
    except ValueError as e:
        raise RuntimeError(f"tool parameter file missing or invalid: {path}") from e
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise RuntimeError(f"tool parameter file is not an object schema: {path}")
    for name, allowed in (enums or {}).items():
        if schema.get("properties", {}).get(name, {}).get("enum") != []:
            raise RuntimeError(f'parameter \'{name}\' has no "enum": [] slot in {path}')
        schema["properties"][name]["enum"] = list(allowed)
    return schema


def load_plugin_settings(plugin_file: str | Path) -> dict[str, str]:
    """``settings.json`` neben dem Plugin lesen — das Tool-Plugin-Pendant
    zu :meth:`BaseChannel.load_settings` (SSOT statt Boilerplate pro
    Plugin; vorher hielten zwei Plugins je eine eigene Kopie).

    Args:
        plugin_file: ``__file__`` des Plugin-Moduls.
    """
    import json
    from pathlib import Path
    path = Path(plugin_file).parent / "settings.json"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        data: dict[str, str] = json.load(f)
        return data


def save_plugin_settings(plugin_file: str | Path, settings: dict[str, str]) -> None:
    """``settings.json`` neben dem Plugin schreiben (Gegenstück zu
    :func:`load_plugin_settings`). Der Save-Pfad der Plugin-Verwaltung ruft die
    ``_save_settings``-Methode des Plugins (Duck-Typing-Konvention,
    ``plugin_admin``), die hierher delegiert — plugin-eigene
    Nacharbeit (z.B. ein Cache-Reload) bleibt dort."""
    import json
    from pathlib import Path
    path = Path(plugin_file).parent / "settings.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)


# ── Plugin i18n (i18n.json in the plugin directory) ──────────────
# Every plugin (tool and channel) carries its own user-facing texts in its
# own i18n.json: {"key": {"de": "...", "en": "..."}}. Name and description
# are required and read ONLY through plugin_display_name/plugin_description,
# so the plugin list, tool pills, credential modal, Message Hub and the
# sub-agent schema all show the same text in the same language.

PLUGIN_DISPLAY_NAME_KEY = "plugin_display_name"
PLUGIN_DESCRIPTION_KEY = "plugin_description"


def plugin_dir_of(plugin: object) -> Path:
    """Directory of a loaded plugin instance (its package)."""
    import inspect
    from pathlib import Path
    return Path(inspect.getfile(type(plugin))).parent


def load_plugin_i18n(plugin_dir: Path) -> dict[str, dict[str, str]]:
    """Read ``<plugin_dir>/i18n.json``. Read fresh on every call, like the
    tool description files: edit the file, the next render shows it."""
    import json
    path = plugin_dir / "i18n.json"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        data: dict[str, dict[str, str]] = json.load(f)
    return data


# A plugin's own colours (``theme.json`` in its folder, beside its texts): a name as the core's (theme.COLORS) and a
# colour in one of the forms the core's take. Nothing else reaches the stylesheet (/app/theme.css) as it is.
PLUGIN_THEME_FILE = "theme.json"
_THEME_NAME = re.compile(r"[a-z][a-z0-9_]*")
_THEME_COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}|rgba?\([0-9.,%\s]+\)")


def plugin_theme_colors(plugin_dir: Path) -> dict[str, str]:
    """The plugin's own colours, name → CSS colour ({} without a ``theme.json``). Read fresh, like its texts.

    Raises:
        ValueError: a name or a colour the stylesheet cannot take as it is (the file is the plugin's packaging error).
    """
    import json

    path = plugin_dir / PLUGIN_THEME_FILE
    if not path.exists():
        return {}
    colours: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
    wrong = sorted(f"{name}: {value!r}" for name, value in colours.items()
                   if not (isinstance(value, str) and _THEME_NAME.fullmatch(name) and _THEME_COLOUR.fullmatch(value)))
    if wrong:
        raise ValueError(f"{plugin_dir.name}/{PLUGIN_THEME_FILE}: no colour of the stylesheet: {wrong}")
    return colours


def _required_text(plugin_dir: Path, translations: dict[str, dict[str, str]], key: str, lang: str) -> str:
    """The one rule for a plugin text: a missing key, language or an empty text is a packaging error of the plugin,
    not something to paper over."""
    text = translations.get(key, {}).get(lang, "")
    if not text:
        raise RuntimeError(f"plugin i18n missing: {plugin_dir.name}/i18n.json → {key}[{lang}]")
    return text


def plugin_i18n_text(plugin_dir: Path, key: str, lang: str) -> str:
    """A required plugin text. Fail-loud (``_required_text``), a file that cannot be read as well."""
    return _required_text(plugin_dir, load_plugin_i18n(plugin_dir), key, lang)


def plugin_text(plugin_dir: Path, key: str, lang: str | None = None, count: int | None = None, **values: Any) -> str:
    """One of a plugin's texts (its i18n.json) in ``lang``, filled with ``values``: the plugin's counterpart of the
    core's ``t()``. ``lang`` as ``t()`` takes it (``TranslationManager.resolve_lang``): None for the UI language, an
    unknown one for the default. With ``count`` the same plural rule (``i18n.plural_key``), ``{count}`` filled."""
    from .i18n import TranslationManager, plural_key

    if count is not None:
        key = plural_key(key, count)
        values["count"] = count
    return plugin_i18n_text(plugin_dir, key, TranslationManager.resolve_lang(lang)).format(**values)


def plugin_i18n_texts(plugin_dir: Path, lang: str) -> dict[str, str]:
    """Every text of the plugin in ``lang``, each required (``_required_text``)."""
    translations = load_plugin_i18n(plugin_dir)
    return {key: _required_text(plugin_dir, translations, key, lang) for key in translations}


def plugin_display_name(plugin: object, lang: str) -> str:
    """User-facing plugin name in ``lang``."""
    return plugin_i18n_text(plugin_dir_of(plugin), PLUGIN_DISPLAY_NAME_KEY, lang)


def plugin_description(plugin: object, lang: str) -> str:
    """User-facing one- or two-sentence plugin description in ``lang``."""
    return plugin_i18n_text(plugin_dir_of(plugin), PLUGIN_DESCRIPTION_KEY, lang)


_plugin_tool_names_cache: dict[str, set[str]] = {}


def _plugin_tool_names(plugin: Any) -> set[str]:
    """Tool-Namen eines Plugins (gecacht) — fürs Gate des ``_intro``-Texts.
    Leere Menge, wenn nicht ermittelbar (Caller schließt dann NICHT aus)."""
    key = getattr(plugin, "name", plugin.__class__.__name__)
    cached = _plugin_tool_names_cache.get(key)
    if cached is not None:
        return cached
    names: set[str] = set()
    try:
        ctx = PluginContext(agent_id="_promptscan", lang="de", session_id="")
        names = {t.name for t in plugin.get_tools(ctx)}
    except Exception as exc:  # noqa: BLE001 — a plugin that cannot list its tools without a session: its intro is not gated, logged
        from .logging_utils import log_exception
        log_exception(f"Plugin {key}: tools not listable for the intro gate", exc)
        names = set()
    _plugin_tool_names_cache[key] = names
    return names


# ============================================================
# TOOL PLUGIN
# ============================================================

@dataclass
class PluginContext:
    """Context passed to tool plugins when creating tools."""

    agent_id: str
    lang: str
    session_id: str
    user_query: str = ""
    max_tier: int = 4        # Max allowed tool tier in this context
    source: str = "browser"  # Origin: browser, scheduler, webhook or a channel's name
    trust: str = "external"  # Owner verdict of the sender (security.resolve_trust_label)
    llm_history: list = field(default_factory=list)  # Conversation history for tools
    # Channel-spezifische Metadaten (z.B. {"room": "wohnzimmer"} für einen Kanal, der in Räumen spricht,
    # {"chat_id": 123} für einen Chat-Kanal). Wird vom Channel-Plugin beim Tool-Build
    # befüllt und von den Werkzeugen eines Plugins gelesen (z.B. der Raum als Ziel einer Wiedergabe).
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class BackgroundPart:
    """Something a plugin keeps running in the background: a coroutine that runs until it is cancelled.

    ``in_hub``: in the Message Hub's own thread, where work that must not hold up the pages runs (a channel's
    listener, the scheduler's jobs); otherwise on the server's loop (cleanups, supervisors that touch objects the
    pages' requests use too).

    ``privacy``: the part runs while its plugin is off too. Only for data protection: deleting the plugin's stored
    data once its retention has passed, so nothing it kept outlives its time because the plugin was switched off.
    Nothing else may run while a plugin is off (off means off); a part that also does other work checks the plugin's
    switch for that work itself."""

    factory: Callable[[], Coroutine[Any, Any, None]]
    in_hub: bool = False
    privacy: bool = False


@runtime_checkable
class ToolPlugin(Protocol):
    """Protocol that every tool plugin must satisfy.

    **Optional** ``background_parts() -> dict[str, BackgroundPart]``: what the plugin keeps running (name -> part).
    It runs exactly while the plugin is on (``plugin_background.sync_background_parts``, at start and after every
    switch); a plugin without background work omits the method. **Optional** ``on_switched_off()`` (async, called
    while the plugin is still loaded) and ``on_switched_on()``: what the plugin has to do at the switch itself,
    e.g. stop what runs for the moment or let missed appointments lapse. **Optional** ``on_startup()`` (async): what the
    plugin does once when the server starts, awaited for every plugin, on or off, after the background parts and before
    the first request (``plugin_background.start_up_plugins``); off, the plugin itself decides to do nothing; a failure
    is logged and the next plugin's hook runs. **Optional** ``on_shutdown()`` (async): what
    the plugin closes when the server ends (a login at a device), awaited for every plugin, on or off, after the Message
    Hub stopped (``plugin_background.shut_down_plugins``); a failure is logged and the next plugin's hook runs.

    **Optional** ``api: PluginApi``: the HTTP endpoints only this plugin serves. Behind the caller's check they answer
    409 while the plugin is off (``api/app.mount_plugin_routers``, run by ``api.build_api``), except its ``privacy``
    endpoints (seeing and deleting stored data), which answer then too. Likewise a background part marked ``privacy``
    (deleting stored data past its retention) runs while the plugin is off.

    **Optional** ``media_library: MediaLibrary``: the library the plugin plays media from, offered by the core to the
    channels while the plugin is on and available (``lib/media_library.media_library``): a channel's sink reports
    positions there, a channel's command resumes there, without importing the plugin. At most one plugin reports one.

    **Optional** ``file_areas: dict[str, FileArea]``: areas of the file requester the plugin brings (name → area,
    ``lib/file_areas.file_area``), 409 while the plugin is off. A name may be neither the core's nor another plugin's.

    **Optional** ``tool_bubble(tool_name, result) -> ToolBubble | None``: what one result of the plugin's own tool adds
    to the turn's bubble (``lib/bubble.ToolBubble``: artifacts where the tool ran, descriptions over the pictures the
    answer shows, debug lines); None for a tool not its own. The LLM pipeline asks every plugin that is on; of a result
    the core reads only its own protocol (``function_calling.SILENT_REPLY``, the error form ``{"error": …}``).

    **Optional** ``upload_folders: list[UploadFolder]``: folders the plugin serves under ``/_upload/`` (URL path,
    directory, route name, login needed; ``session_parent``: a folder per session that goes with the session's chat;
    ``sendable``: a channel's send tool may attach its files; ``thumbnails``: shown side by side in a message's gallery).
    Mounted, on or off, when the server app is built (``upload_files.mount_upload_folders``) and fed into the path
    tables of ``vision_utils``. A URL path or route name of the core's or another plugin's is an error.

    **Optional** ``gpu_release_items: dict[str, GpuReleaseItem]``: what of the plugin can hold a card (name → item with
    ``holders()`` and ``release()``), listed and freed by GPU-Orc through ``/api/gpu/holders`` and ``/api/gpu/release``
    (``lib/gpu_release.gpu_release_items``), on or off. A name two plugins report is an error.

    **Optional** ``needs_image_model: bool``: while the plugin is on it needs the image model at any moment (a tool that
    looks at a live picture in the middle of an answer): the core holds the image model's space on the cards
    (``lib/image_model.space_held``). How the image model stays is the core's setting, not the plugin's.

    **Optional** ``document_source`` / ``document_source_key``: a source of the documents page
    (``lib/document_sources``).

    **Optional** ``separate_document_folders: tuple[str, ...]``: folders of the documents folder that only the plugin's
    own tools search (a corpus of its own): a document search without a folder leaves them out, one that names the
    folder searches it (``document_store.separate_document_folders``), on or off. A folder two plugins claim is an error
    that stops the server's start.

    **Optional** ``side_channels: list[SideChannel]``: chats the plugin keeps under a channel name of its own, e.g. the
    chat its alerts land in (``AlertEvent.producer`` is the channel of their session); the session list and the bubbles
    show their emoji and name, on or off (``message_processor.channel_emoji``, ``channel_display_label``).

    **Optional** ``reading_proxy_hosts: tuple[str, ...]``: hosts of a reading proxy the plugin's tools fetch through
    (``https://<host>/<address>`` reads the page ``<address>``); the core counts such an address as the page it stands
    for (``url_utils.strip_reader_proxy``, on or off).

    **Optional** ``oauth_provider: OAuthProvider``: the sign-in provider the plugin brings (``lib/oauth/broker.py``;
    the core knows none of its own). The plugin's settings window then offers to connect and disconnect
    (``plugin_admin.oauth_link``, ``oauth_disconnect``), its tools get their token with
    ``oauth_broker.get_token(provider)``. With it, optionally ``aggregated_scopes() -> list[str]`` (the rights a sign-in
    asks for) and ``oauth_grant_current(granted) -> bool`` (whether the rights granted suffice for its settings).
    """

    name: str
    # User-facing name and description live in the plugin's own i18n.json
    # (plugin_display_name / plugin_description) — see plugin_display_name().

    def is_available(self) -> bool:
        """Check if this plugin can run right now (config flags, services, etc.)."""
        ...

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        """Return Tool instances bound to the given context."""
        ...

    def get_prompt_instructions(self, lang: str, granted_tools: set[str]) -> str:
        """Prompt-Anleitung fürs System-Prompt. ``granted_tools`` = die für
        diesen Agent freigeschalteten Tool-Namen (immer eine Liste, auch leer).
        Das Plugin liefert NUR die Anleitung der erlaubten Tools — siehe
        :func:`load_plugin_instructions` (atomare Fragmente pro Tool).
        Leerer String, wenn der Agent kein Tool dieses Plugins hat."""
        ...

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        """The status string of a call of this tool: shown while it runs, then kept as a small note at that place of the bubble (bubble.KIND_TOOL_NOTE). Empty string if not owned."""
        ...


# ============================================================
# CHANNEL PLUGIN
# ============================================================

@dataclass(frozen=True)
class NumberRange:
    """A numeric field's rule, the one place for both sides: the form renders ``<input type="number">`` with these
    bounds and saving refuses a value outside them (``plugin_admin.save_form``). ``maximum`` None: no upper bound."""

    minimum: float
    maximum: float | None = None
    integer: bool = False


PORT_NUMBER = NumberRange(1, 65535, integer=True)    # a TCP port


@dataclass
class CredentialField:
    """Describes a single credential field for the Settings UI.

    If placeholder is set but default is not, placeholder is used as default.
    This prevents the UI showing a hint that looks like a value but saves empty.

    Storage:
        is_secret=True  → stored in .env (passwords, tokens, API keys)
        is_secret=False → stored in plugin's settings.json (ports, paths, engines)
    """

    env_key: str            # Environment variable name (also used as settings.json key)
    label_key: str          # i18n key for the label; ``<label_key>_hint`` is its explanation (shown under the field when the form's light bulb is on)
    placeholder: str = ""
    default: str = ""
    is_password: bool = False
    is_secret: bool = False  # True = .env, False = plugin settings.json
    width_ratio: int = 1    # Relative width in a row
    group: str = ""         # Group fields into one hstack
    options: list[tuple[str, str]] | None = None  # If set, render as dropdown: [(value, label), ...]
    number: NumberRange | None = None  # If set, a number input; an empty value stays allowed (the plugin's default)

    def __post_init__(self) -> None:
        if self.placeholder and not self.default:
            self.default = self.placeholder
        # Passwords are always secrets
        if self.is_password:
            self.is_secret = True


# One row of a plugin's table setting, by column key (a number column holds a number).
TableRow = dict[str, str | int | float]
# One row of a plugin's status list, by column key (a bool is shown as yes or no).
StatusRow = dict[str, str | bool]


@dataclass(frozen=True)
class TableColumn:
    """One column of a ``TableSetting``: its key in a row, the i18n key of its heading (plugin's own i18n.json).

    A password column (``is_password``) follows the rules of a single password field of the form: the plugin keeps the
    value (for instance in the credential broker), ``TableSetting.load`` returns it (or ``""`` for none), but the core
    never sends it to the browser. The form shows the cell empty, and says per row whether one is stored. An empty
    cell sent back by Save means "keep the stored one"; a filled one is a new password."""

    key: str
    label_key: str
    is_number: bool = False     # shown and sent as a number, not as text
    placeholder: str = ""       # shown in an empty cell; a key of the plugin's i18n.json is shown translated (like a label), anything else as written
    is_password: bool = False   # a masked input; its value never reaches the browser (see above)
    # If set, the cell is a dropdown: [(value, label), ...] like a ``CredentialField``'s options, the labels translated
    # the same way (a key of the plugin's i18n.json or plain text).
    options: list[tuple[str, str]] | None = None


@dataclass(frozen=True)
class TableSetting:
    """A list of rows a plugin keeps in its own place (a file of its own, not settings.json), edited as a table in
    the plugin's settings form. The plugin lists it in its ``table_settings``; ``label_key`` heads the table and
    ``<label_key>_hint`` (visible text, not a tooltip) explains it. ``save`` validates the rows, raises ``Invalid``
    with the reason, and writes them; the same rules as when the plugin reads the file.

    Passwords (columns with ``is_password``): ``load`` returns the stored value in the row, or ``""``; the core blanks
    it before the form is built and only reports per row which password columns hold one. ``save`` gets every row as
    the form sends it: an empty password cell means "keep the stored password of this row". The core knows no row
    identity, so the plugin matches the cell to its stored value itself (for instance by the row's name) and refuses
    with ``Invalid`` a row that has no password stored and sends none. A password must not appear in an ``Invalid``
    message, a log line or any other output of the plugin."""

    key: str
    label_key: str
    columns: list[TableColumn]
    load: Callable[[], list[TableRow]]
    save: Callable[[list[TableRow]], None]


@dataclass(frozen=True)
class StatusColumn:
    key: str
    label_key: str
    is_time: bool = False       # the cell is an ISO time stamp, shown in the viewer's local time


@dataclass(frozen=True)
class StatusTable:
    """A read-only list in the plugin's settings form: what the plugin knows only at run time (the devices connected
    right now). The plugin lists it in its ``status_tables``; ``label_key`` heads it, ``<label_key>_hint`` explains it
    and ``<label_key>_empty`` is the text for no rows (visible text, not a tooltip). A cell is a string, or a bool
    (shown as yes or no)."""

    key: str
    label_key: str
    columns: list[StatusColumn]
    rows: Callable[[], list[StatusRow]]


@dataclass(frozen=True)
class PluginApi:
    """The HTTP endpoints only one plugin serves (paths under ``/api``), as the plugin reports them (its ``api``). The
    core mounts ``router`` whether the plugin is on or off (``api/app.mount_plugin_routers``): first the caller is
    checked, then the plugin's switch (409 while it is off), then the endpoint runs. So no one who may not call an
    endpoint learns whether its plugin is on.

    ``service_token``: the credential service (``<SERVICE>_API_TOKEN``) whose ``Authorization: Bearer`` token every
    endpoint of the router takes instead of the login cookie, for a caller outside the browser (e.g. Agent-Orc); the
    core then lets exactly these endpoints (path and method) past the cookie gate. None: the login cookie, like every
    page of AIfred.

    ``privacy``: the endpoints that stay open while the plugin is off. Only for data protection: seeing what the
    plugin has stored about people and deleting it, so a user can always see and remove that data, whatever the
    switch says. Nothing else belongs here (off means off). The core mounts them without the switch's check, always
    behind the login cookie (never the ``service_token``), and before ``router``, so on a path both could match these
    win."""

    router: APIRouter
    service_token: str | None = None
    privacy: APIRouter | None = None


@dataclass(frozen=True)
class SideChannel:
    """A chat a plugin keeps under a channel name of its own that is no channel of its own (no listener, no replies;
    e.g. one chat for the messages between all rooms, or the chat the alerts of a tool plugin land in: an alert's
    producer is the channel of its session, ``alert_bus.AlertEvent.producer``). A channel lists it in its
    ``side_channels``, a tool plugin in its optional attribute of that name; the session list and the bubbles show it
    with ``emoji`` and the text of ``label_key`` (plugin's own i18n.json), whether the plugin is on or off."""

    name: str
    emoji: str
    label_key: str


class BaseChannel(ABC):
    """Abstract base class for all message channel plugins."""

    # True: wer über diesen Kanal spricht, ist immer der eingetragene User (ein Sprachgerät im Haus,
    # solange es keine Sprecher-Erkennung gibt). False: nur ein Treffer in
    # user_mapping.json macht eine Nachricht zur User-Nachricht.
    speaker_is_user: bool = False

    # True: der Kanal zeigt Markdown an oder setzt es um (Browser-artig: Tabellen, Überschriften); der
    # Prompt bekommt dann die Formatregeln (shared/formatting). False: die Antwort wird gesprochen
    # (Sprachgerät) oder als reiner Text gezeigt (Chat ohne Markdown), Formatregeln wären dort falsch.
    markdown_output: bool = True

    # True: eine Ansage auf diesem Kanal wird in Räumen gesprochen (``announce_rooms`` nennt sie), nicht an jemanden
    # geschickt; Horarium und Meldungen gehen dann über ``message_processor.announce_into_rooms``.
    speaks_in_rooms: bool = False

    # True: der Kanal spielt eine fertige Aufnahme (WAV-Datei) in einem seiner Räume ab (``play_recording``), nicht nur
    # einen Text. So erreicht eine Durchsage, die ein anderer Kanal aufgenommen hat, auch diese Räume, ohne dass beide
    # Kanäle voneinander wissen (``message_processor.recording_rooms_of_other_channels``). Setzt ``speaks_in_rooms`` voraus.
    plays_recordings: bool = False

    # True: the words that come in over this channel are read for a mode switch and an addressee (the intent
    # detection, turn_service). False: they never are — the speakers are not the owner (a visitor at the door);
    # the channel picks the agent itself via metadata["wake_agent"].
    reads_intent: bool = True

    def turn_language(self) -> str | None:
        """The language the channel's turns speak when it reads no intent; None = the interface's. Read only for a
        channel whose words are never read for an intent (``reads_intent`` False): its turns then run in this language,
        not the interface's."""
        return None

    def background_parts(self) -> dict[str, BackgroundPart]:
        """What this channel keeps running besides its listener, named like a tool plugin names its parts
        (``<name>_<zweck>``). A ``privacy`` part (deleting stored data past its retention) runs while the channel is off
        too, the others only while the channel's main switch is on (``plugin_background.wanted_parts``). A part must not
        take the channel's own name: that key is its listener's."""
        return {}

    async def on_switched_off(self) -> None:
        """What must end when the channel's main switch (``monitor``) goes off, run by ``plugin_admin.set_channel``
        while the channel is still loaded, after the switches are saved and before its background parts are synced.
        What the channel only keeps while it is on needs nothing here: the listener ends with the sync, and a
        ``privacy`` part runs while the channel is off."""
        return

    # ── Security (security.py asks; the channel alone knows its senders) ────

    # The highest tool tier a message on this channel may reach unless the user sets one in the Plugin Manager
    # (security.default_tier). TIER_COMMUNICATE: a sender outside the house may get an answer, not more.
    default_tier: int = TIER_COMMUNICATE

    # Tool calls this channel may make per window (security.rate_limit; 0 = unlimited), overridable in .env as
    # SECURITY_RATE_LIMIT_<NAME>.
    default_rate_limit: int = 0

    # True: every sender that reaches this channel is one the owner admitted by a mark the sender cannot choose (a
    # numeric id on an allowlist that fails closed, a device in the house signed in by token); a plugin may then offer
    # what only the owner's own may see (security.senders_verified). False: a sender can pass for another (a mail's
    # From) or the allowlist is open ("*", domains), whoever the message claims to come from.
    verified_senders: bool = False

    def is_owner(self, sender: str, metadata: dict) -> bool:
        """Whether this message comes from the owner (security._is_owner): it lifts the tier to OWNER_TIER and gives
        the "owner" trust label. Only what the channel can verify counts, never a name a sender can choose.
        Default: nobody."""
        return False

    def recipient_from_mapping(self, entry: dict) -> str:
        """Where an autonomous send (a job's result, an alert) to a user goes, from their entry in
        user_mapping.json (``{"<channel>": [ids …], …}``); empty when the entry names none on this channel.
        Default: the first id under the channel's name."""
        ids = entry.get(self.name, [])
        if ids:
            return ids[0] if isinstance(ids, list) else str(ids)
        return ""

    def fallback_recipient(self) -> str:
        """Where an autonomous send goes when nobody is named and user_mapping.json knows nobody on this channel;
        empty for none (the default), the send then does not happen."""
        return ""

    # ── Plugin Settings (settings.json in plugin directory) ────

    def _settings_path(self) -> Path:
        """Path to this plugin's settings.json."""
        from pathlib import Path
        return Path(__file__).parent.parent / "plugins" / "channels" / f"{self.name}_channel" / "settings.json"

    def load_settings(self) -> dict[str, str]:
        """Load plugin settings from settings.json. Returns empty dict if not found."""
        import json
        path = self._settings_path()
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                data: dict[str, str] = json.load(f)
                return data
        return {}

    def save_settings(self, settings: dict[str, str]) -> None:
        """Save plugin settings to settings.json."""
        import json
        path = self._settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False)

    # ── Plugin i18n (i18n.json in plugin directory) ────────────

    def load_i18n(self) -> dict[str, dict[str, str]]:
        """Load plugin translations from i18n.json.

        Format: {"key": {"de": "Deutsch", "en": "English"}, ...}
        """
        return load_plugin_i18n(plugin_dir_of(self))

    def translate(self, key: str, lang: str = "de") -> str:
        """Translate a key using this plugin's i18n.json. Falls back to key itself."""
        translations = self.load_i18n()
        entry = translations.get(key)
        if entry:
            return entry.get(lang, entry.get("de", key))
        return key

    @property
    @abstractmethod
    def name(self) -> str:
        ...

    @property
    @abstractmethod
    def icon(self) -> str:
        ...

    @property
    @abstractmethod
    def emoji(self) -> str:
        """Textzeichen für die Chat-Bubble (``icon`` ist ein Lucide-Name für die Einstellungen)."""
        ...

    @property
    @abstractmethod
    def credential_fields(self) -> list[CredentialField]:
        ...

    @abstractmethod
    def is_configured(self) -> bool:
        ...

    @abstractmethod
    def apply_credentials(self, values: dict[str, str]) -> None:
        ...

    @abstractmethod
    async def listener_loop(self) -> None:
        ...

    @abstractmethod
    async def send_reply(self, outbound: OutboundMessage, original: InboundMessage) -> None:
        ...

    @abstractmethod
    def build_context(self, message: InboundMessage) -> str:
        ...

    def situation(self, lang: str) -> str | None:
        """The situation of an agent answering this channel's message when it is not the user's conversation
        (another assistant asks); the agent then gets no layers addressed to the user
        (prompt_loader.agent_system_prompt, answers_user). None: the user's conversation
        (shared/conversation_roles)."""
        return None

    @property
    def always_reply(self) -> bool:
        """If True, auto-reply is always on (no toggle shown in UI).

        Override to return True for channels where a reply is always
        expected (e.g. chat services). Default: False (toggle shown).
        """
        return False

    @property
    def has_allowlist(self) -> bool:
        """If True, an allowlist row is shown in the UI.

        Override to return False for channels that don't need sender
        filtering (e.g. local hardware, no external senders).
        """
        return True

    @property
    def audio_output(self) -> AudioOutputChannel | None:
        """The audio sink this channel brings (its devices as targets ``"<name>:<room>"`` for whoever plays), None for
        none. The core offers it only while the channel's main switch is on (``audio_channels.channel_sinks``); off,
        its targets are gone."""
        return None

    @property
    def api(self) -> PluginApi | None:
        """The HTTP endpoints only this channel serves (``PluginApi``), None for none. Behind the caller's check they
        answer 409 while the channel's main switch is off (``api/app.mount_plugin_routers``, run by
        ``api.build_api``)."""
        return None

    def announce_rooms(self, target: str) -> list[str]:
        """For a channel that ``speaks_in_rooms``: the rooms an announcement to ``target`` is spoken in right now, only
        those it reaches; empty when it reaches none. ``target`` as every caller writes it: empty or ``"*"`` for all
        rooms, ``"@<group>"`` for a group, otherwise one room. A channel that speaks in rooms must name them; any
        other is never asked."""
        raise NotImplementedError(f"channel {self.name} speaks in rooms but names none")

    async def play_recording(
        self, room: str, wav_path: str, label: str, reply_to: tuple[str, str] | None = None,
    ) -> None:
        """For a channel that ``plays_recordings``: play the WAV file in ``room`` (one of ``announce_rooms("*")``), as
        loud and as long as it is. Returns when it has been sent; raises with the reason when it cannot be played
        (the caller then counts the room as not reached: a recording that does not run must not count as sent).
        ``label`` is the caller's log prefix. ``reply_to`` is the channel and the room the recording came from; a
        channel that listens after a recording can give its answer back to that room (it plays there the same way).
        ``None`` when the caller does not name where it came from. A channel that does not play recordings is never
        asked."""
        raise NotImplementedError(f"channel {self.name} plays no recordings")

    def speaker_room_for(self, address: str) -> str | None:
        """The room where this channel can speak at the device ``address`` names (the address a page showing that
        device knows it by), None when it cannot. The channel alone knows its devices; the core asks every enabled
        channel (``camera_speakers.speaker_at``) and the one that answers is the one that speaks — no channel knows
        another."""
        return None

    @property
    def side_channels(self) -> list[SideChannel]:
        """The chats this plugin keeps under channel names of their own (``SideChannel``). Default: none."""
        return []

    def build_reply_metadata(self, message: InboundMessage) -> dict:
        return {}

    def format_outbound(self, text: str) -> dict[str, str]:
        """Convert agent Markdown output into channel-specific format(s).

        Default: passthrough — channels that natively render Markdown
        need no conversion. Override for channels whose
        recipients cannot render Markdown (mail, plain-text chats …).
        See :mod:`aifred.lib.markdown_render` for shared converters.

        Returns a dict — keys are channel-defined. Convention:
            ``{"text": "..."}``           plain/rendered representation
            ``{"text": "...", "html": ...}``  mail-style multipart
            ``{"text": "...", "parse_mode": "..."}``  a chat service's format hint
        """
        return {"text": text}

    def channel_log(self, msg: str, level: LogCategory = "info") -> None:
        """Log to log file, stderr (→ journalctl), and the session's debug
        console when a ``session_scope`` is active.

        Use this for all channel lifecycle messages (connect, disconnect,
        errors, received/sent messages) so they survive worker restarts.
        During a turn of the channel the line shows live in the debug console
        of the session's open pages (until 08.11.2026 it reached only the
        session file, and a Vue page saw it after reopening the session).
        """
        from .debug_bus import show_in_session
        from .logging_utils import log_message
        log_message(msg, level)
        print(f"[{self.name}] {msg}", file=sys.stderr, flush=True)
        show_in_session(msg)

    def load_settings_to_env(self) -> None:
        """Load plugin settings.json into os.environ at boot time.

        settings.json has priority over .env for non-secret values.
        This ensures the latest saved config is used, not stale .env entries.
        Runs at plugin discovery.
        """
        import os
        settings = self.load_settings()
        for key, value in settings.items():
            if value:
                os.environ[key] = value

    def get_tools(self, ctx: PluginContext) -> list[Tool]:
        """Optional: Return tools this channel provides for LLM function calling.

        Override to expose channel-specific tools (e.g. a send tool).
        Default: no tools.
        """
        return []
