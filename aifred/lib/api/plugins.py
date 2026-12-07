"""Plugins for the Vue settings: the tool plugins and channels with their switches, a plugin's settings form and its
OAuth connection (lib/plugin_admin.py). A password never comes back: the form says whether one is set."""

import asyncio
from dataclasses import asdict
from typing import TYPE_CHECKING

from fastapi import Query, Response
from pydantic import BaseModel, ConfigDict, Field

from ..logging_utils import log_message
from ..plugin_base import StatusRow, TableRow
from .app import api_app
from .schemas import ChoiceOption

if TYPE_CHECKING:
    from ..plugin_admin import StatusView, TableView


class ToolPluginRow(BaseModel):
    name: str
    label: str
    description: str = Field(description="From the plugin's own i18n.json, switched on or off")
    enabled: bool
    has_settings: bool
    needs_connection: bool = Field(description="An OAuth plugin without a connection with the rights it needs")


class ChannelRow(BaseModel):
    name: str
    label: str
    description: str
    configured: bool
    monitor: bool = Field(description="The channel is on")
    listener: bool = Field(description="It listens in the background (a channel that always answers: with the switch)")
    auto_reply: bool
    always_reply: bool
    tier: int | None = Field(description="What a message of the channel may make AIfred do; null: no tier")


class PluginOverview(BaseModel):
    tools: list[ToolPluginRow]
    channels: list[ChannelRow]
    tiers: list[ChoiceOption]
    film_folders: list[str] = Field(description="URL paths of the plugins' folders (on or off) whose films a chat "
                                                "bubble plays where its text names them (upload_files.film_folders)")


class ToolSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class ChannelChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monitor: bool | None = None
    listener: bool | None = None
    auto_reply: bool | None = None
    tier: int | None = None


class FormOption(BaseModel):
    value: str
    label: str


class FormNumber(BaseModel):
    minimum: float
    maximum: float | None = Field(description="No upper bound when null")
    integer: bool


class FormField(BaseModel):
    key: str
    label: str
    hint: str = Field(description="What the field means: shown as text under the field when the form's light bulb is on; empty when the plugin has no explanation")
    placeholder: str
    password: bool = Field(description="Never sent back: is_set says whether one is stored")
    group: str = Field(description="Fields of one group stand in one row")
    width: int
    options: list[FormOption]
    value: str
    is_set: bool
    number: FormNumber | None = Field(description="Set for a number field: a number input within these bounds")


class FormTableColumn(BaseModel):
    key: str
    label: str
    is_number: bool = Field(description="Shown and sent as a number")
    placeholder: str
    is_password: bool = Field(description="A masked input: its cells are always empty here; an empty cell sent back keeps the stored password")
    options: list[FormOption] = Field(default_factory=list, description="(value, label) of a dropdown cell; empty: a text cell")


class FormTable(BaseModel):
    key: str
    label: str
    hint: str = Field(description="What the table is for, always shown as text")
    columns: list[FormTableColumn]
    rows: list[TableRow] = Field(description="One object per row, by column key; a password cell is always empty")
    stored: list[list[str]] = Field(description="Parallel to rows: the keys of the password columns that hold a password in that row")


class FormStatusColumn(BaseModel):
    key: str
    label: str
    is_time: bool = Field(description="The cell is an ISO time stamp, shown in the viewer's local time")


class FormStatus(BaseModel):
    key: str
    label: str
    hint: str = Field(description="What the list shows, always shown as text")
    empty: str = Field(description="The text for no rows")
    columns: list[FormStatusColumn]
    rows: list[StatusRow] = Field(description="One object per row, by column key; a bool is shown as yes or no")


class PluginForm(BaseModel):
    plugin: str
    title: str
    fields: list[FormField]
    tables: list[FormTable]
    status: list[FormStatus] = Field(description="Read-only lists of what the plugin knows at run time (read again: GET status)")
    oauth_provider: str = Field(description="How the UI names the plugin's sign-in provider (OAuth); empty without one")
    connected: bool
    rights_missing: bool = Field(description="Connected, but a service switched on since needs a new consent")


class FormValues(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, str] = Field(description="By field key; an empty password keeps the stored one")
    tables: dict[str, list[TableRow]] = Field(default_factory=dict, description="The rows of each table, by table key")


class OAuthLink(BaseModel):
    url: str = Field(description="The provider's sign-in page; '' without the provider's client credentials")


def _overview() -> PluginOverview:
    from ..plugin_admin import channels, tier_choices, tools
    from ..prompt_loader import get_language
    from ..upload_files import film_folders

    lang = get_language()
    return PluginOverview(
        tools=[ToolPluginRow(**asdict(row)) for row in tools(lang)],
        channels=[ChannelRow(**asdict(row)) for row in channels(lang)],
        tiers=[ChoiceOption(id=str(tier), label=label) for tier, label in tier_choices(lang)],
        film_folders=film_folders(),
    )


def _status(name: str) -> list[FormStatus]:
    from ..plugin_admin import status
    from ..prompt_loader import get_language

    return _status_models(status(name, get_language()))


def _status_models(described: "list[StatusView]") -> list[FormStatus]:
    return [FormStatus(**asdict(table)) for table in described]


def _table_model(table: "TableView") -> FormTable:
    """The form's table, a column's options as (value, label) objects (the described view holds plain pairs)."""
    columns = [FormTableColumn(**{**asdict(column), "options": [FormOption(value=value, label=label) for value, label in column.options]})
               for column in table.columns]
    return FormTable(**{**asdict(table), "columns": columns})


def _form(name: str) -> PluginForm:
    from ..plugin_admin import form
    from ..prompt_loader import get_language

    described = form(name, get_language())
    fields = [FormField(**{**asdict(field), "options": [FormOption(value=value, label=label) for value, label in field.options]})
              for field in described.fields]
    tables = [_table_model(table) for table in described.tables]
    return PluginForm(plugin=described.plugin, title=described.title, fields=fields, tables=tables, status=_status_models(described.status),
                      oauth_provider=described.oauth_provider,
                      connected=described.connected, rights_missing=described.rights_missing)


@api_app.get("/plugins", response_model=PluginOverview, tags=["Plugins"])
async def plugins_overview() -> PluginOverview:
    return await asyncio.to_thread(_overview)


@api_app.put("/plugins/tools/{name}", response_model=PluginOverview, tags=["Plugins"])
async def plugins_tool_switch(name: str, switch: ToolSwitch) -> PluginOverview:
    """Switch a tool plugin on or off, with what the plugin itself does then (``on_switched_off``/``on_switched_on``,
    its background parts); 404 for no such plugin."""
    from ..plugin_admin import set_tool

    await set_tool(name, switch.enabled)
    log_message(f"🔌 Plugin {name} {'enabled' if switch.enabled else 'disabled'}")
    return await asyncio.to_thread(_overview)


@api_app.patch("/plugins/channels/{name}", response_model=PluginOverview, tags=["Plugins"])
async def plugins_channel_change(name: str, change: ChannelChange) -> PluginOverview:
    """A channel's switches or tier; its listener starts or stops as they say. 404 for no such channel, 409 for
    switching on one that is not set up, 422 for a tier that does not exist."""
    from ..plugin_admin import set_channel

    changes = change.model_dump(exclude_none=True)
    await set_channel(name, **changes)
    log_message(f"📨 Channel {name}: {changes}")
    return await asyncio.to_thread(_overview)


@api_app.get("/plugins/{name}/form", response_model=PluginForm, tags=["Plugins"])
async def plugins_form(name: str) -> PluginForm:
    """The plugin's settings form in the UI language; 404 for a plugin without one."""
    return await asyncio.to_thread(_form, name)


@api_app.get("/plugins/{name}/status", response_model=list[FormStatus], tags=["Plugins"])
async def plugins_status(name: str) -> list[FormStatus]:
    """The plugin's read-only status lists as they are now (the devices connected right now …), for the form's refresh
    button; 404 for a plugin without a settings form."""
    return await asyncio.to_thread(_status, name)


@api_app.put("/plugins/{name}/form", response_model=PluginForm, tags=["Plugins"])
async def plugins_form_save(name: str, saved: FormValues) -> PluginForm:
    """Store the form (secrets in .env, the rest in the plugin's settings.json); a channel is switched on with its
    listener. 422 for a field it does not have, an option it does not offer or a table row the plugin refuses (the
    text names the row and the field)."""
    from ..plugin_admin import save_form

    await save_form(name, saved.values, saved.tables)
    log_message(f"🔧 Plugin {name}: settings saved ({sorted(saved.values)}, tables {sorted(saved.tables)})")
    return await asyncio.to_thread(_form, name)


@api_app.get("/plugins/{name}/oauth-link", response_model=OAuthLink, tags=["Plugins"])
async def plugins_oauth_link(name: str, origin: str = Query(..., description="The page's own address (scheme://host[:port])")) -> OAuthLink:
    """The provider's sign-in page for the plugin; the provider sends the user back to ``origin``."""
    from ..plugin_admin import oauth_link

    return OAuthLink(url=await asyncio.to_thread(oauth_link, name, origin))


@api_app.delete("/plugins/{name}/oauth", status_code=204, tags=["Plugins"])
async def plugins_oauth_disconnect(name: str) -> Response:
    from ..plugin_admin import oauth_disconnect

    await oauth_disconnect(name)
    log_message(f"🔌 Plugin {name}: OAuth disconnected")
    return Response(status_code=204)
