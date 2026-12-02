"""Unified plugin registry — discovers channels and tools from subdirectories.

Scans:
- aifred/plugins/channels/ → BaseChannel instances
- aifred/plugins/tools/    → ToolPlugin instances

A plugin is a package folder (``__init__.py``) whose name is the plugin's name.

A tool plugin is switched off by a marker in its folder, ``.disabled``. The marker is machine-local
(gitignored); the code stays where git keeps it, so its tests run and updates reach it while it is
off. Without a marker a plugin is on: a new plugin needs nothing, a deleted one takes its marker along.

A channel has no marker: its main switch is ``monitor`` in the settings (``channel_toggles``, see
``channel_is_on``). Off means off for both: what belongs to the plugin alone stops with it (``plugin_background``)
and nothing reaches it any more (``require_plugin_enabled``, ``require_channel_on``).
"""

from __future__ import annotations

import importlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .plugin_base import (
    PLUGIN_DESCRIPTION_KEY,
    PLUGIN_DISPLAY_NAME_KEY,
    BaseChannel,
    ToolPlugin,
    plugin_display_name,
    plugin_i18n_text,
    plugin_i18n_texts,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from .function_calling import Tool
    from .plugin_base import PluginContext

logger = logging.getLogger(__name__)


def _plugins_root() -> Path:
    return Path(__file__).parent.parent / "plugins"


DISABLED_MARKER = ".disabled"
_SUBDIRS = {"channel": "channels", "tool": "tools"}
CHANNEL_TOGGLES = "channel_toggles"      # settings.json: per channel its switches (monitor, listener, auto_reply)


def _plugin_dirs(plugin_type: str) -> list[Path]:
    """The plugins of one kind, switched on or off: every package folder in its subdirectory."""
    base = _plugins_root() / _SUBDIRS[plugin_type]
    return [d for d in sorted(base.iterdir()) if (d / "__init__.py").exists() and not d.name.startswith("_")]


def _is_switched_off(plugin_dir: Path) -> bool:
    return (plugin_dir / DISABLED_MARKER).exists()


# ============================================================
# CHANNEL REGISTRY
# ============================================================

_channels: dict[str, BaseChannel] = {}
_channels_discovered = False


def _discover_channels() -> None:
    """Import the channel plugins and collect their BaseChannel instances (on or off: the switch is ``channel_is_on``).
    Collected aside and made known at once at the end: a call meanwhile (another thread) must not see half of them."""
    global _channels, _channels_discovered
    if _channels_discovered:
        return

    from .logging_utils import log_exception, log_message

    found: dict[str, BaseChannel] = {}
    for plugin_dir in _plugin_dirs("channel"):
        try:
            mod = importlib.import_module(f".channels.{plugin_dir.name}", package="aifred.plugins")
            # Look for a module-level instance of BaseChannel
            for attr_name in dir(mod):
                obj = getattr(mod, attr_name)
                if isinstance(obj, BaseChannel) and obj.name not in found:
                    found[obj.name] = obj
                    obj.load_settings_to_env()
                    log_message(f"Plugin Registry: channel '{obj.name}' registered")
        except Exception as exc:  # noqa: BLE001 — one broken plugin must not stop the others (plugin atomicity)
            log_exception(f"Plugin Registry: failed to load channel '{plugin_dir.name}'", exc)
    _channels = found
    _channels_discovered = True


def get_channel(name: str) -> BaseChannel | None:
    _discover_channels()
    return _channels.get(name)


def all_channels() -> dict[str, BaseChannel]:
    _discover_channels()
    return dict(_channels)


def channel_switch(name: str, switch: str) -> bool:
    """One of a channel's switches in the settings (``monitor``, ``listener``, ``auto_reply``); off when never set."""
    from .settings import load_settings

    toggles = load_settings().get(CHANNEL_TOGGLES) or {}
    return bool((toggles.get(name) or {}).get(switch))


def channel_is_on(name: str) -> bool:
    """The channel exists and its main switch (``monitor``) is on. The one answer for: its listener runs, it offers
    tools, it is offered as a target, something may be sent through it."""
    return get_channel(name) is not None and channel_switch(name, "monitor")


def on_channels() -> dict[str, BaseChannel]:
    """The channels whose main switch is on."""
    return {name: channel for name, channel in all_channels().items() if channel_switch(name, "monitor")}


def plugin_label(plugin: object) -> str:
    """A plugin's name as the user reads it, in the UI language."""
    from .prompt_loader import get_language

    return plugin_display_name(plugin, get_language())


def require_channel_on(name: str) -> None:
    """``Conflict`` (409, in the UI language) for a channel that is switched off; ``Missing`` for none of that name."""
    from .user_error import Conflict, Missing

    channel = get_channel(name)
    if channel is None:
        raise Missing("no_plugin", plugin=name)
    if not channel_switch(name, "monitor"):
        raise Conflict("channel_off", plugin=plugin_label(channel))


# ============================================================
# TOOL PLUGIN REGISTRY
# ============================================================

_tools: list[ToolPlugin] | None = None
# Every tool plugin, switched on or off (``tool_plugins_on_or_off``); forgotten with ``_tools`` at every reload.
_tools_on_or_off: list[ToolPlugin] | None = None
# Counted up by every reload (``_reload_tools``). Who builds one of the lists above notes it at the start and keeps the
# list only if no reload came meanwhile (another thread switched a plugin): otherwise the list holds the plugins of
# before the switch, and keeping it would undo the switch until the next one.
_tools_generation = 0


def get_tool_plugin(name: str) -> ToolPlugin | None:
    """Get a tool plugin by name."""
    for p in discover_tools():
        if p.name == name:
            return p
    return None


def _tool_plugin_in(plugin_dir: Path) -> ToolPlugin | None:
    """The tool plugin of a folder of ``_plugin_dirs("tool")``, switched on or off (its module is imported either way)."""
    plugin = getattr(importlib.import_module(f".tools.{plugin_dir.name}", package="aifred.plugins"), "plugin", None)
    return plugin if isinstance(plugin, ToolPlugin) else None


def get_tool_plugin_on_or_off(name: str) -> ToolPlugin | None:
    """A tool plugin by name, switched on or off (its module is imported either way). Only for what has to work
    with the plugin off, its settings form; whatever acts as the plugin asks ``get_tool_plugin``."""
    path = _plugin_dir(name)
    return None if path is None else _tool_plugin_in(path)


def tool_plugins_on_or_off() -> list[ToolPlugin]:
    """Every tool plugin, switched on or off: for what has to exist while a plugin is off, e.g. its endpoints, which
    then answer with its refusal. One that fails to import is logged and left out, as in ``discover_tools``.

    Cached like ``discover_tools`` (the path tables of ``vision_utils`` ask for every path they resolve) and forgotten
    with it at every switch (``_reload_tools``); the list is built aside and made known at once at the end: a call
    meanwhile (another thread) must not see half of it, and it is kept only if no switch came meanwhile
    (``_tools_generation``)."""
    global _tools_on_or_off
    if _tools_on_or_off is not None:
        return _tools_on_or_off

    from .logging_utils import log_exception

    generation = _tools_generation

    plugins: list[ToolPlugin] = []
    for plugin_dir in _plugin_dirs("tool"):
        try:
            plugin = _tool_plugin_in(plugin_dir)
        except Exception as exc:  # noqa: BLE001 — one broken plugin must not stop the others (plugin atomicity)
            log_exception(f"Plugin Registry: failed to load tool '{plugin_dir.name}'", exc)
            continue
        if plugin is not None:
            plugins.append(plugin)
    if generation == _tools_generation:
        _tools_on_or_off = plugins
    return plugins


def reported_by_tool_plugins(
    attribute: str, what: str, keys: Callable[[Any], Iterable[str]], *, verb: str = "brought",
    taken_by_core: Callable[[str], bool] | None = None,
) -> list[tuple[str, Any]]:
    """Every entry the tool plugins report under ``attribute``, on or off, in the plugins' order, each with the name of
    its plugin: the items of a list, the ``(name, value)`` pairs of a dict. ``keys`` gives the names an entry claims
    (a folder its URL path and route name, an area its name); ``what`` names such an entry in the error.

    Raises:
        RuntimeError: a name two plugins claim, or one the core has (``taken_by_core``): which of them is meant must
        not be chance.
    """
    owners: dict[str, str] = {}
    found: list[tuple[str, Any]] = []
    for plugin in tool_plugins_on_or_off():
        reported = getattr(plugin, attribute, None) or []
        for entry in (reported.items() if isinstance(reported, dict) else reported):
            for key in keys(entry):
                if taken_by_core is not None and taken_by_core(key):
                    raise RuntimeError(f"plugin '{plugin.name}' brings the {what} '{key}', a name of the core's")
                if key in owners:
                    raise RuntimeError(f"{what} '{key}' is {verb} by both plugins '{owners[key]}' and '{plugin.name}'")
                owners[key] = plugin.name
            found.append((plugin.name, entry))
    return found


def offered_by_one_tool_plugin(attribute: str, what: str) -> Any:
    """What the one enabled, available tool plugin reports under ``attribute`` (an offer to the core, e.g. its media
    library), None when none does: a plugin that is off, missing or not available offers nothing.

    Raises:
        RuntimeError: two such plugins report one; which of them is reached must not be chance.
    """
    offering = [(plugin.name, offer) for plugin in discover_tools()
                if (offer := getattr(plugin, attribute, None)) is not None and plugin.is_available()]
    if len(offering) > 1:
        raise RuntimeError(f"more than one plugin reports a {what}: {', '.join(name for name, _ in offering)}")
    return offering[0][1] if offering else None


def discover_tools() -> list[ToolPlugin]:
    """All ToolPlugin instances that are not switched off. Cached; the list is built aside and made known at once at
    the end: a call meanwhile (another thread) must not see half of it, and it is kept only if no switch came
    meanwhile (``_tools_generation``)."""
    global _tools
    if _tools is not None:
        return _tools

    from .logging_utils import log_exception, log_message

    generation = _tools_generation
    found: list[ToolPlugin] = []
    for plugin_dir in _plugin_dirs("tool"):
        if _is_switched_off(plugin_dir):
            continue
        try:
            mod = importlib.import_module(f".tools.{plugin_dir.name}", package="aifred.plugins")
        except Exception as exc:  # noqa: BLE001 — one broken plugin must not stop the others (plugin atomicity)
            log_exception(f"Plugin Registry: failed to load tool '{plugin_dir.name}'", exc)
            continue

        plugin = getattr(mod, "plugin", None)
        if plugin is not None and isinstance(plugin, ToolPlugin):
            # Invariant: plugin.name MUST equal the folder name — the UI,
            # toggles and enable/disable all key on the folder, get_tool_plugin
            # matches plugin.name against it. A mismatch silently hides the
            # plugin from the Plugin-Manager (no gear/lightbulb). Warn loudly.
            if plugin.name != plugin_dir.name:
                log_message(
                    f"Plugin Registry: tool '{plugin_dir.name}' declares "
                    f"name='{plugin.name}' — MUST match the folder name, else "
                    f"it is invisible to the Plugin-Manager UI.", "warning"
                )
            found.append(plugin)

    log_message(f"Plugin Registry: {len(found)} tool plugins: {[p.name for p in found]}")
    if generation == _tools_generation:
        _tools = found
    return found


def document_source_owners() -> dict[str, str]:
    """The tool plugin (name) behind each document source key, switched on or off: a plugin names its source in
    ``document_source_key``, so the key is known while the plugin is off (the source itself exists only while on)."""
    owners: dict[str, str] = {}
    for plugin_dir in _plugin_dirs("tool"):
        plugin = get_tool_plugin_on_or_off(plugin_dir.name)
        key = getattr(plugin, "document_source_key", None)
        if key is not None:
            owners[key] = plugin_dir.name
    return owners


def collect_plugin_tools(ctx: PluginContext) -> list[tuple[ToolPlugin | BaseChannel, list[Tool]]]:
    """Every available tool plugin and configured channel with the tools it
    offers in ``ctx`` — the one plugin-selection rule of the toolkit factory.
    Tier and whitelist filters come afterwards, at the caller."""
    collected: list[tuple[ToolPlugin | BaseChannel, list[Tool]]] = []
    for plugin in discover_tools():
        if plugin.is_available():
            collected.append((plugin, plugin.get_tools(ctx)))
    for channel in on_channels().values():
        if channel.is_configured():
            collected.append((channel, channel.get_tools(ctx)))
    return [(owner, tools) for owner, tools in collected if tools]


def tool_groups_on_offer(ctx: PluginContext) -> list[dict[str, Any]]:
    """What an agent can be granted right now, for the agent editor: memory first, the core's groups
    (``core_tool_groups``), one group per plugin, the channels together at the end. A plugin switched off or not
    connected offers nothing, so it has no group; nor has a core group that offers nothing in ``ctx`` (the document
    tools outside the owner's contexts)."""
    from .agent_memory import MEMORY_TOOL_TIERS
    from .core_tool_groups import CORE_TOOL_GROUPS

    def group(name_de: str, name_en: str, tools: list[tuple[str, int]]) -> dict[str, Any]:
        return {"name_de": name_de, "name_en": name_en, "names": [name for name, _ in tools],
                "tools": [{"name": name, "tier": tier} for name, tier in tools]}

    groups = [group("Memory", "Memory", list(MEMORY_TOOL_TIERS.items()))]
    for core in CORE_TOOL_GROUPS:
        rows = [(tool.name, tool.tier) for tool in core.tools(ctx)]
        if rows:
            groups.append(group(core.name("de"), core.name("en"), rows))
    channel_tools: list[tuple[str, int]] = []
    for owner, tools in collect_plugin_tools(ctx):
        rows = [(tool.name, tool.tier) for tool in tools]
        if isinstance(owner, BaseChannel):
            channel_tools += rows
        else:
            groups.append(group(plugin_display_name(owner, "de"), plugin_display_name(owner, "en"), rows))
    if channel_tools:
        groups.append(group("Channels", "Channels", channel_tools))
    return groups


# ============================================================
# RELOAD (after a tool plugin is switched on or off)
# ============================================================

def _reload_tools() -> None:
    """Forget the lists of tool plugins and discover them again: who is on now follows the markers.

    The plugins' modules stay loaded (a plugin is imported on or off anyway, ``tool_plugins_on_or_off``). Until
    01.12.2026 every switch of any tool plugin removed all of them from ``sys.modules``: the next import built a
    second copy of each plugin's module state (its watchers, worker processes, players) beside
    the one the mounted endpoints and the running parts still held. What a plugin switched off must stop, it stops
    itself (``on_switched_off``, its background parts); new code of a plugin takes effect after a restart.

    Tool plugins only: the channels stay as they are, their listeners keep running. Until
    06.11.2026 this reloaded the channels too and cancelled their hub workers, which nothing
    started again — every switch in the Plugin Manager took every channel off the air until the next
    restart. Channels go on and off through their own
    toggles (``channel_toggles``), which start and stop their workers.
    """
    _forget_tool_lists()
    discover_tools()


def _forget_tool_lists() -> None:
    """Forget both lists of tool plugins (``_tools``, ``_tools_on_or_off``) and count the generation up: a list being
    built right now holds the plugins of before the switch and is not kept."""
    global _tools, _tools_on_or_off, _tools_generation
    _tools_generation += 1
    _tools = None
    _tools_on_or_off = None


# ============================================================
# LIST / ENABLE / DISABLE (for Plugin Manager UI)
# ============================================================

def list_all_plugins() -> list[dict[str, str]]:
    """List all tool plugins, switched on or off, with status (a channel is switched by its settings, not listed here).

    Returns: [{"name": "<folder>", "file": "<folder>", "type": "tool", "enabled": "1"}, ...]
    """
    result: list[dict[str, str]] = []

    def _texts(path: Path) -> dict[str, str]:
        """Name and description in both UI languages, read from the plugin's own
        i18n.json — works for plugins switched off too, which are not loaded."""
        return {
            f"{field}_{lang}": plugin_i18n_text(path, key, lang)
            for field, key in (("display", PLUGIN_DISPLAY_NAME_KEY), ("description", PLUGIN_DESCRIPTION_KEY))
            for lang in ("de", "en")
        }

    def _has_credentials(stem: str) -> str:
        """Whether a tool plugin has a settings form, switched on or off."""
        return "1" if getattr(get_tool_plugin_on_or_off(stem), "credential_fields", None) else ""

    for plugin_dir in _plugin_dirs("tool"):
        name = plugin_dir.name
        result.append({
            "name": name, **_texts(plugin_dir), "file": name, "type": "tool",
            "enabled": "" if _is_switched_off(plugin_dir) else "1",
            "has_credentials": _has_credentials(name),
        })

    result.sort(key=lambda p: p["name"])
    return result


# The tool plugins' texts for the interface per language, read once (``plugin_ui_texts``).
_ui_texts: dict[str, dict[str, str]] = {}


def plugin_ui_texts(lang: str) -> dict[str, str]:
    """Every tool plugin's own texts (its i18n.json; switched on or off) in ``lang`` for the interface, each under
    ``<plugin>.<key>``: a plugin's keys are its own (each has e.g. ``plugin_display_name``), its name keeps them apart
    from another plugin's, and no core key has a dot (tests/test_app_shell.py). Read once per language. A plugin whose
    file cannot be read or misses a text (``plugin_i18n_texts``) is logged and its texts are left out: one broken
    plugin must not keep the interface, not even its login, from loading."""
    if lang in _ui_texts:
        return _ui_texts[lang]
    from .logging_utils import log_exception

    texts: dict[str, str] = {}
    for plugin_dir in _plugin_dirs("tool"):
        try:
            own = plugin_i18n_texts(plugin_dir, lang)
        except Exception as exc:  # noqa: BLE001 — one broken plugin must not stop the others (plugin atomicity)
            log_exception(f"Plugin Registry: texts of tool '{plugin_dir.name}' left out ({plugin_dir / 'i18n.json'})", exc)
            continue
        texts.update({f"{plugin_dir.name}.{key}": text for key, text in own.items()})
    _ui_texts[lang] = texts
    return texts


# The tool plugins' colours as CSS variables, read once (``plugin_theme_css``).
_theme_css: str | None = None


def plugin_theme_css() -> str:
    """A ``:root`` block with every tool plugin's own colours (its theme.json; switched on or off, like its texts) as
    ``--<plugin>-<name>`` (underscores as hyphens), "" when no plugin brings any. The core's colours are theme.COLORS
    alone; a plugin's names cannot reach them (``--aifred-…``). Read once. A plugin whose file cannot be read or holds
    a value that is no colour is logged and left out, as its texts would be."""
    global _theme_css
    if _theme_css is not None:
        return _theme_css
    from .logging_utils import log_exception
    from .plugin_base import PLUGIN_THEME_FILE, plugin_theme_colors

    lines: list[str] = []
    for plugin_dir in _plugin_dirs("tool"):
        try:
            colours = plugin_theme_colors(plugin_dir)
        except Exception as exc:  # noqa: BLE001 — one broken plugin must not stop the others (plugin atomicity)
            log_exception(f"Plugin Registry: colours of tool '{plugin_dir.name}' left out ({plugin_dir / PLUGIN_THEME_FILE})", exc)
            continue
        prefix = plugin_dir.name.replace("_", "-")
        lines += [f"    --{prefix}-{name.replace('_', '-')}: {value};" for name, value in colours.items()]
    _theme_css = ":root {\n" + "\n".join(lines) + "\n}" if lines else ""
    return _theme_css


def _plugin_dir(name: str) -> Path | None:
    """The folder of the tool plugin ``name``; None if there is no such plugin."""
    path = _plugins_root() / _SUBDIRS["tool"] / name
    return path if path in _plugin_dirs("tool") else None


def files_of_tool_plugins_on(file_name: str) -> list[Path]:
    """The file ``file_name`` in the folder of every tool plugin that is switched on and brings one, in the plugins'
    order. Pure filesystem check (no plugin import): for a helper outside the server that reads what the plugins bring
    (the Bibliothek's labels of a plugin's documents)."""
    return [plugin_dir / file_name for plugin_dir in _plugin_dirs("tool")
            if not _is_switched_off(plugin_dir) and (plugin_dir / file_name).is_file()]


def is_plugin_enabled(name: str) -> bool:
    """True if the tool plugin exists and is not switched off.

    Pure filesystem check (no plugin import) — safe to call from lib modules
    like vision_prewarm without a circular import.
    """
    path = _plugin_dir(name)
    return path is not None and not _is_switched_off(path)


def require_plugin_enabled(name: str) -> None:
    """``Conflict`` (409, in the UI language) for a tool plugin that is switched off: what belongs to it alone answers
    with this instead of working."""
    from .user_error import Conflict

    if not is_plugin_enabled(name):
        path = _plugins_root() / _SUBDIRS["tool"] / name
        from .prompt_loader import get_language

        raise Conflict("plugin_off", plugin=plugin_i18n_text(path, PLUGIN_DISPLAY_NAME_KEY, get_language()) or name)


def disable_plugin(name: str) -> bool:
    """Switch a tool plugin off (set its marker) and reload the tools. False if there is no such plugin."""
    path = _plugin_dir(name)
    if path is None:
        return False
    (path / DISABLED_MARKER).touch()
    _reload_tools()
    return True


def enable_plugin(name: str) -> bool:
    """Switch a tool plugin on (remove its marker) and reload the tools. False if there is no
    such plugin or it is not switched off."""
    path = _plugin_dir(name)
    if path is None:
        return False
    marker = path / DISABLED_MARKER
    if not marker.exists():
        return False
    marker.unlink()
    _reload_tools()
    return True
