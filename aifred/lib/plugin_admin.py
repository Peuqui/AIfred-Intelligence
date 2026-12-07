"""The plugins as the settings pages manage them: tool plugins on or off, channels (on, listening, answering on their
own, their security tier) and a plugin's settings form (secrets in .env, the rest in the plugin's settings.json) with
its OAuth connection. One place for the page and the API.

A password never leaves the server: the form only says whether one is set, and an empty password field keeps the
stored one. Field texts come from the plugin's own i18n.json, the page's frame from the central one.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .formatting import format_number
from .plugin_base import (
    CredentialField,
    NumberRange,
    StatusRow,
    StatusTable,
    TableRow,
    TableSetting,
    load_plugin_i18n,
    plugin_description,
    plugin_dir_of,
    plugin_display_name,
)
from .plugin_registry import CHANNEL_TOGGLES
from .user_error import Conflict, Invalid, Missing

if TYPE_CHECKING:
    from .oauth.broker import OAuthProvider

CHANNEL_TIERS = "channel_security_tiers"
NO_TIER_CHANNELS = ("browser",)     # the user in front of the screen: no tier to choose


def translated_key(key: str, plugin: object, lang: str) -> str | None:
    """A credential field's i18n key from the plugin's own i18n.json; None when the plugin does not know it (a
    label written as plain text)."""
    text = load_plugin_i18n(plugin_dir_of(plugin)).get(key, {}).get(lang, "")
    return text or None


def translated_options(options: list[tuple[str, str]], plugin: object, lang: str) -> list[tuple[str, str]]:
    """A dropdown's (value, label) pairs, the labels translated (plain-text labels stay as written)."""
    return [(value, translated_key(label, plugin, lang) or label) for value, label in options]


# ── The list ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ToolRow:
    name: str
    label: str
    description: str          # "" for a plugin switched off (it is not loaded)
    enabled: bool
    has_settings: bool        # it has a settings form
    needs_connection: bool    # an OAuth plugin without a connection carrying the rights it needs


@dataclass(frozen=True)
class ChannelRow:
    name: str
    label: str
    description: str
    configured: bool
    monitor: bool             # the channel is on
    listener: bool            # it listens in the background (a channel that always answers: with the switch)
    auto_reply: bool          # it answers on its own
    always_reply: bool
    tier: int | None          # what a message of the channel may make AIfred do; None: no tier (the browser)


def _oauth_provider(plugin: Any) -> OAuthProvider | None:
    """The sign-in provider the plugin brings (``oauth_provider``), None for a plugin without OAuth."""
    return getattr(plugin, "oauth_provider", None)


def _oauth_current(plugin: Any) -> bool:
    """Connected with every right the plugin's settings need (a plugin without ``oauth_grant_current`` takes any)."""
    from .oauth import oauth_broker

    provider = _oauth_provider(plugin)
    if provider is None or not oauth_broker.is_connected(provider.name):
        return False
    check = getattr(plugin, "oauth_grant_current", None)
    return check is None or bool(check(oauth_broker.granted_scopes(provider.name)))


def tools(lang: str) -> list[ToolRow]:
    from .plugin_registry import get_tool_plugin, list_all_plugins

    rows = []
    for entry in list_all_plugins():
        if entry["type"] != "tool":
            continue
        plugin = get_tool_plugin(entry["name"])     # None while switched off
        oauth = plugin is not None and _oauth_provider(plugin) is not None
        rows.append(ToolRow(
            name=entry["name"], label=entry[f"display_{lang}"], description=entry[f"description_{lang}"],
            enabled=bool(entry["enabled"]), has_settings=bool(entry["has_credentials"]),
            needs_connection=oauth and not _oauth_current(plugin),
        ))
    return sorted(rows, key=lambda row: row.label.casefold())     # by the name shown, not by the folder


def _channel_settings(settings: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The switches and tiers of the channels in ``settings`` (the file's content)."""
    return dict(settings.get(CHANNEL_TOGGLES) or {}), dict(settings.get(CHANNEL_TIERS) or {})


def channels(lang: str) -> list[ChannelRow]:
    from .plugin_registry import all_channels
    from .settings import load_settings

    toggles, tiers = _channel_settings(load_settings())
    rows = []
    for name, plugin in all_channels().items():
        switches = toggles.get(name) or {}
        rows.append(ChannelRow(
            name=name, label=plugin_display_name(plugin, lang), description=plugin_description(plugin, lang),
            configured=plugin.is_configured(), monitor=bool(switches.get("monitor")),
            listener=bool(switches.get("listener")), auto_reply=bool(switches.get("auto_reply")),
            always_reply=bool(plugin.always_reply),
            tier=None if name in NO_TIER_CHANNELS else int(tiers.get(name, plugin.default_tier)),
        ))
    return sorted(rows, key=lambda row: row.label.casefold())


def tier_choices(lang: str) -> list[tuple[int, str]]:
    from .i18n import t
    from .security import TIER_I18N_KEYS

    return [(tier, f"T{tier} — {t(label_key, lang=lang)}") for tier, label_key, _description in TIER_I18N_KEYS]


# ── Switches ─────────────────────────────────────────────────────────────


async def set_tool(name: str, enabled: bool) -> None:
    """Switch a tool plugin on or off (its ``.disabled`` marker). ``Missing`` for no such plugin. An OAuth plugin
    without its connection offers no tools until connected (its form; the list says ``needs_connection``).
    Off means off at once: the plugin's own ``on_switched_off`` runs first (while it is still loaded), then its
    background parts stop; switching it on lets its ``on_switched_on`` run before they start. The image model follows
    a need the plugin reports (``image_model.follow_live``: loaded or unloaded when "always loaded" comes into or goes
    out of effect)."""
    import asyncio

    from .browser_push import notify_changed
    from .image_model import follow_live, live_in_effect
    from .plugin_background import sync_background_parts
    from .plugin_registry import (
        disable_plugin,
        enable_plugin,
        get_tool_plugin,
        is_plugin_enabled,
        list_all_plugins,
    )

    if name not in {entry["name"] for entry in list_all_plugins() if entry["type"] == "tool"}:
        raise Missing("no_plugin", plugin=name)
    if enabled == is_plugin_enabled(name):
        return
    live_before = await asyncio.to_thread(live_in_effect)
    if not enabled:
        hook = getattr(get_tool_plugin(name), "on_switched_off", None)
        if hook is not None:
            await hook()
        disable_plugin(name)
    else:
        enable_plugin(name)
        hook = getattr(get_tool_plugin(name), "on_switched_on", None)
        if hook is not None:
            hook()
    await sync_background_parts()
    notify_changed("plugins")
    # After the switch is done and shown: a refused unload is the image model's error, not the switch's.
    await follow_live(live_before)


def _lang() -> str:
    from .prompt_loader import get_language

    return get_language()


async def set_channel(
    name: str, *, monitor: bool | None = None, listener: bool | None = None, auto_reply: bool | None = None,
    tier: int | None = None,
) -> None:
    """Change a channel's switches or tier and start or stop its listener as they say. ``Missing`` for no such
    channel, ``Conflict`` for switching on a channel that is not configured (its form first), ``Invalid`` for a
    tier that does not exist or a channel without tiers. Off means off at once: with the main switch going off, the
    channel's own ``on_switched_off`` runs after the switches are saved and before the listener stops."""
    from .browser_push import notify_changed
    from .plugin_background import sync_background_parts
    from .plugin_registry import channel_switch, get_channel
    from .security import TIER_I18N_KEYS
    from .settings import edit_settings

    plugin = get_channel(name)
    if plugin is None:
        raise Missing("no_plugin", plugin=name)
    if monitor and not plugin.is_configured():
        raise Conflict("channel_not_configured", plugin=plugin_display_name(plugin, _lang()))
    if tier is not None and (name in NO_TIER_CHANNELS or tier not in {level for level, _, _ in TIER_I18N_KEYS}):
        raise Invalid("unknown_tier", value=tier)
    was_on = channel_switch(name, "monitor")     # read before the save: the hook runs only for a channel that was on

    def apply(saved: dict[str, Any]) -> None:
        toggles, tiers = _channel_settings(saved)
        switches = dict(toggles.get(name) or {})
        switches.update({key: value for key, value in (("monitor", monitor), ("listener", listener),
                                                        ("auto_reply", auto_reply)) if value is not None})
        toggles[name] = switches
        saved[CHANNEL_TOGGLES] = toggles
        if tier is not None:
            saved[CHANNEL_TIERS] = {**tiers, name: tier}

    if not edit_settings(apply):
        from .user_error import NotDone

        raise NotDone("settings_not_saved")
    if monitor is False and was_on:
        # Off means off at once: what the channel itself keeps running while it is on (a conversation at a door) ends
        # here, while it is still loaded; its listener stops with the sync below.
        await plugin.on_switched_off()
    # Its listener runs as the switches say (plugin_background): the main switch off stops it, whatever else is set.
    await sync_background_parts()
    notify_changed("plugins")


# ── The settings form ────────────────────────────────────────────────────


@dataclass(frozen=True)
class FormField:
    key: str                          # its environment variable (also its key in the plugin's settings.json)
    label: str
    hint: str                         # what the field means (``<label_key>_hint``): the form shows it under the field when the light bulb is on
    placeholder: str
    password: bool                    # never sent: ``is_set`` says whether one is stored
    group: str                        # fields of one group stand in one row
    width: int
    options: list[tuple[str, str]]    # (value, label) of a dropdown
    value: str
    is_set: bool
    number: NumberRange | None        # a number input with these bounds


@dataclass(frozen=True)
class TableColumnView:
    key: str
    label: str
    is_number: bool
    placeholder: str
    is_password: bool
    options: list[tuple[str, str]]   # (value, label) of a dropdown cell, labels translated; empty: a text cell


@dataclass(frozen=True)
class TableView:
    """A plugin's table setting (``TableSetting``) as the form shows it: heading, visible explanation, columns, rows.
    A password cell is always ``""`` in ``rows``; ``stored`` runs parallel to ``rows`` and names, per row, the password
    columns that hold a password (the form's "stored" placeholder, like ``FormField.is_set``). A separate list, not a
    flag inside the row: a row stays a plain ``column key -> cell`` dict, which is exactly what Save sends back."""

    key: str
    label: str
    hint: str
    columns: list[TableColumnView]
    rows: list[TableRow]
    stored: list[list[str]]


@dataclass(frozen=True)
class StatusColumnView:
    key: str
    label: str
    is_time: bool


@dataclass(frozen=True)
class StatusView:
    """A plugin's read-only status list (``StatusTable``) as the form shows it: heading, visible explanation, the text
    for no rows, columns, rows."""

    key: str
    label: str
    hint: str
    empty: str
    columns: list[StatusColumnView]
    rows: list[StatusRow]


@dataclass(frozen=True)
class Form:
    plugin: str
    title: str
    fields: list[FormField]
    tables: list[TableView]
    status: list[StatusView]
    oauth_provider: str               # how the UI names the plugin's sign-in provider; "" without OAuth
    connected: bool                   # connected with the rights the settings need
    rights_missing: bool              # connected, but a service switched on since needs a new consent


def _plugin(name: str) -> tuple[Any, list[CredentialField], bool]:
    """The plugin, its fields and whether it is a channel; ``Missing`` for no plugin with a settings form."""
    from .plugin_registry import get_channel, get_tool_plugin_on_or_off

    channel = get_channel(name)
    plugin: Any = channel if channel is not None else get_tool_plugin_on_or_off(name)
    fields = list(getattr(plugin, "credential_fields", None) or []) if plugin is not None else []
    if not fields:
        raise Missing("no_plugin_form", plugin=name)
    return plugin, fields, channel is not None


def _stored_settings(plugin: Any, is_channel: bool) -> dict[str, str]:
    if is_channel:
        return dict(plugin.load_settings())
    loader = getattr(plugin, "_load_settings", None)
    return dict(loader()) if callable(loader) else {}


def _table_settings(plugin: Any) -> list[TableSetting]:
    return list(getattr(plugin, "table_settings", None) or [])


def _table_view(plugin: Any, table: TableSetting, lang: str) -> TableView:
    """The table as the form shows it. A password never leaves here: each password cell is blanked, only the fact that
    the row has one goes on."""
    password_keys = [column.key for column in table.columns if column.is_password]
    loaded = table.load()
    stored = [[key for key in password_keys if row.get(key)] for row in loaded]
    rows = [{key: "" if key in password_keys else cell for key, cell in row.items()} for row in loaded]
    return TableView(
        key=table.key, label=translated_key(table.label_key, plugin, lang) or table.label_key,
        hint=translated_key(f"{table.label_key}_hint", plugin, lang) or "",
        columns=[TableColumnView(column.key, translated_key(column.label_key, plugin, lang) or column.label_key,
                                 column.is_number, translated_key(column.placeholder, plugin, lang) or column.placeholder,
                                 column.is_password, translated_options(column.options or [], plugin, lang))
                 for column in table.columns],
        rows=rows, stored=stored,
    )


def _table_views(plugin: Any, lang: str) -> list[TableView]:
    return [_table_view(plugin, table, lang) for table in _table_settings(plugin)]


def status(name: str, lang: str) -> list[StatusView]:
    """The plugin's read-only status lists as they are right now (the form shows them and refreshes them on its own)."""
    plugin, _fields, _is_channel = _plugin(name)
    tables: list[StatusTable] = list(getattr(plugin, "status_tables", None) or [])
    return [
        StatusView(
            key=table.key, label=translated_key(table.label_key, plugin, lang) or table.label_key,
            hint=translated_key(f"{table.label_key}_hint", plugin, lang) or "",
            empty=translated_key(f"{table.label_key}_empty", plugin, lang) or "",
            columns=[StatusColumnView(column.key, translated_key(column.label_key, plugin, lang) or column.label_key, column.is_time)
                     for column in table.columns],
            rows=table.rows(),
        )
        for table in tables
    ]


def form(name: str, lang: str) -> Form:
    from .i18n import t
    from .oauth import oauth_broker

    plugin, fields, is_channel = _plugin(name)
    stored = _stored_settings(plugin, is_channel)
    described = []
    for field in fields:
        value = os.environ.get(field.env_key, field.default) if field.is_secret else stored.get(field.env_key, os.environ.get(field.env_key, field.default))
        described.append(FormField(
            key=field.env_key, label=translated_key(field.label_key, plugin, lang) or field.label_key,
            hint=translated_key(f"{field.label_key}_hint", plugin, lang) or "", placeholder=field.placeholder,
            password=field.is_password, group=field.group, width=field.width_ratio,
            options=translated_options(field.options or [], plugin, lang), value="" if field.is_password else value,
            is_set=bool(os.environ.get(field.env_key)), number=field.number,
        ))
    provider = _oauth_provider(plugin)
    connected = provider is not None and _oauth_current(plugin)
    return Form(
        plugin=name, title=f"{plugin_display_name(plugin, lang)} — {t('cred_title_suffix', lang=lang)}",
        fields=described, tables=_table_views(plugin, lang), status=status(name, lang),
        oauth_provider="" if provider is None else provider.label, connected=connected,
        rights_missing=provider is not None and oauth_broker.is_connected(provider.name) and not connected,
    )


def _bound(value: float) -> str:
    return format_number(value, 0 if value == int(value) else 2)


def _check_number(field: CredentialField, label: str, value: str) -> None:
    """A numeric field takes a number within its bounds, or nothing (empty: the plugin's default). ``Invalid`` names the
    field by its label and the value as typed."""
    rule = field.number
    if rule is None or not value:
        return
    try:
        number = float(value)
    except ValueError:
        number = math.nan
    if not math.isfinite(number):
        raise Invalid("field_number_invalid", field=label, value=value)
    if rule.integer and number != int(number):
        raise Invalid("field_number_not_integer", field=label, value=value)
    if rule.maximum is None:
        if number < rule.minimum:
            raise Invalid("field_number_minimum", field=label, value=value, minimum=_bound(rule.minimum))
    elif not rule.minimum <= number <= rule.maximum:
        raise Invalid("field_number_range", field=label, value=value, minimum=_bound(rule.minimum), maximum=_bound(rule.maximum))


def _save_tables(plugin: Any, tables: dict[str, list[TableRow]]) -> None:
    """The tables of the form, each through its plugin's own ``save`` (it validates and writes its place)."""
    by_key = {table.key: table for table in _table_settings(plugin)}
    unknown = set(tables) - set(by_key)
    if unknown:
        raise Invalid("unknown_fields", fields=", ".join(sorted(unknown)))
    for key, rows in tables.items():
        columns = {column.key for column in by_key[key].columns}
        for row in rows:
            if set(row) - columns:
                raise Invalid("unknown_fields", fields=", ".join(sorted(set(row) - columns)))
        by_key[key].save(rows)


async def save_form(name: str, values: dict[str, str], tables: dict[str, list[TableRow]] | None = None) -> None:
    """Store the form: secrets in .env (and the environment), the rest in the plugin's settings.json; an empty
    password keeps the stored one. A channel takes the values and is switched on with its listener. The tables
    come first: a row the plugin refuses stops the save before anything else is written. ``Missing`` for no such
    form, ``Invalid`` for a field it does not have, an option it does not offer, a number outside its bounds or a table row the
    plugin refuses."""
    from dotenv import set_key

    from .config import PROJECT_ROOT

    plugin, fields, is_channel = _plugin(name)
    by_key = {field.env_key: field for field in fields}
    unknown = set(values) - set(by_key)
    if unknown:
        raise Invalid("unknown_fields", fields=", ".join(sorted(unknown)))
    for key, value in values.items():
        offered = [option for option, _label in by_key[key].options or []]
        if offered and value not in offered:
            raise Invalid("unknown_option", field=key, value=value)
        _check_number(by_key[key], translated_key(by_key[key].label_key, plugin, _lang()) or by_key[key].label_key, value)
    _save_tables(plugin, tables or {})
    env_path = str(PROJECT_ROOT / ".env")
    stored = _stored_settings(plugin, is_channel)
    applied: dict[str, str] = {}
    for field in fields:
        value = values.get(field.env_key, "")
        if field.is_password and not value:
            applied[field.env_key] = os.environ.get(field.env_key, "")
            continue
        applied[field.env_key] = value
        if field.is_secret:
            set_key(env_path, field.env_key, value)
        else:
            stored[field.env_key] = value
        os.environ[field.env_key] = value
    if stored:
        if is_channel:
            plugin.save_settings(stored)
        else:
            saver = getattr(plugin, "_save_settings", None)
            if callable(saver):
                saver(stored)
    if is_channel:
        plugin.apply_credentials(applied)
        enabled_key = f"{name.upper()}_ENABLED"
        set_key(env_path, enabled_key, "true")
        os.environ[enabled_key] = "true"
        await set_channel(name, monitor=True, listener=True)


# ── OAuth ────────────────────────────────────────────────────────────────


def oauth_link(name: str, origin: str) -> str:
    """The provider's sign-in page for the plugin, back to ``origin`` (the page's own address); "" without the
    provider's client ID (``OAuthProvider.has_client``). ``Missing`` for a plugin without OAuth."""
    from .oauth import oauth_broker

    plugin, _fields, _is_channel = _plugin(name)
    provider = _oauth_provider(plugin)
    if provider is None:
        raise Missing("no_plugin_oauth", plugin=name)
    if not provider.has_client():
        return ""
    scopes = getattr(plugin, "aggregated_scopes", None)
    redirect = f"{origin.rstrip('/')}/api/oauth/{provider.name}/callback"
    return str(oauth_broker.get_auth_url(provider, list(scopes()) if callable(scopes) else [], redirect))


async def oauth_disconnect(name: str) -> None:
    from .oauth import oauth_broker

    plugin, _fields, _is_channel = _plugin(name)
    provider = _oauth_provider(plugin)
    if provider is None:
        raise Missing("no_plugin_oauth", plugin=name)
    await oauth_broker.disconnect(provider.name)
