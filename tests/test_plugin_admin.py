"""The plugins as the settings page manages them (lib/plugin_admin.py, /api/plugins), with stand-ins for the plugins.

The Reflex page held the logic in its state and sent every stored credential, passwords too, into the browser's
state. Now lib/plugin_admin serves the page, and a password never leaves the server: the form says whether one is set,
and an empty password field keeps it.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from aifred.lib import browser_push, config, plugin_admin, plugin_background, plugin_registry, settings, upload_files
from aifred.lib.plugin_base import CredentialField, NumberRange, StatusColumn, StatusTable, TableColumn, TableRow, TableSetting
from aifred.lib.security import TIER_COMMUNICATE
from aifred.lib.user_error import Conflict, Invalid, Missing


class _Hub:
    def __init__(self) -> None:
        self.running: set[str] = set()

    def registered(self) -> set[str]:
        return set(self.running)

    def register(self, name: str, _factory: Any) -> None:
        self.running.add(name)

    async def start_all(self) -> None:
        return None

    def unregister(self, name: str) -> None:
        self.running.discard(name)


class _Mail:
    """A channel that answers only when told to, with a password and a choice."""

    name = "mail"
    always_reply = False
    default_tier = TIER_COMMUNICATE     # what a channel reports that sets none (BaseChannel)
    credential_fields = [
        CredentialField(env_key="MAIL_USER", label_key="Benutzer", is_secret=True),
        CredentialField(env_key="MAIL_PASSWORD", label_key="Passwort", is_password=True),
        CredentialField(env_key="MAIL_MODE", label_key="Modus", options=[("imap", "IMAP"), ("pop", "POP")]),
        CredentialField(env_key="MAIL_PORT", label_key="Port", number=NumberRange(1, 65535, integer=True)),
        CredentialField(env_key="MAIL_SIMILARITY", label_key="Ähnlichkeit", number=NumberRange(0, 1)),
        CredentialField(env_key="MAIL_MINUTES", label_key="Minuten", number=NumberRange(0)),
    ]

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.applied: dict[str, str] = {}
        self.switched_off = 0                # how often the channel's own off hook ran (the switch test reads it)
        self.rows: list[dict[str, str | int | float]] = [{"name": "a", "limit": 1}]
        self.keys: list[dict[str, str | int | float]] = [{"name": "orc", "secret": "geheim-orc"}, {"name": "hermes", "secret": ""}]
        self.connections: list[dict[str, str | bool]] = [{"host": "10.0.0.5", "since": "2026-11-30T20:15:00+01:00", "busy": False}]

    @property
    def status_tables(self) -> list[StatusTable]:
        return [StatusTable(
            key="connections", label_key="Verbindungen",
            columns=[StatusColumn("host", "Rechner"), StatusColumn("since", "Seit", is_time=True), StatusColumn("busy", "Beschäftigt")],
            rows=lambda: list(self.connections),
        )]

    @property
    def table_settings(self) -> list[TableSetting]:
        return [TableSetting(
            key="things", label_key="Dinge", columns=[TableColumn("name", "Name"), TableColumn("limit", "Grenze", is_number=True)],
            load=lambda: list(self.rows), save=self._save_rows,
        ), TableSetting(
            key="keys", label_key="Schlüssel", columns=[TableColumn("name", "Name"), TableColumn("secret", "Geheimnis", is_password=True, placeholder="Neu")],
            load=lambda: [dict(row) for row in self.keys], save=self._save_keys,
        ), TableSetting(
            key="routes", label_key="Weichen",
            columns=[TableColumn("target", "Ziel", options=[("imap", "IMAP"), ("pop", "POP")]), TableColumn("note", "Notiz")],
            load=list, save=lambda rows: None,
        )]

    def _save_keys(self, rows: list[dict[str, str | int | float]]) -> None:
        """The plugin keeps the secrets; an empty cell keeps the one stored under the row's name."""
        kept = {row["name"]: row["secret"] for row in self.keys}
        merged = [{**row, "secret": row["secret"] or kept.get(row["name"], "")} for row in rows]
        if any(not row["secret"] for row in merged):
            raise Invalid("key_without_secret", catalog=self.folder)
        self.keys = merged

    def _save_rows(self, rows: list[dict[str, str | int | float]]) -> None:
        if any(not row["name"] for row in rows):      # the plugin's own rule, worded in its own i18n.json (catalog)
            raise Invalid("row_without_name", catalog=self.folder)
        self.rows = rows

    def is_configured(self) -> bool:
        return bool(os.environ.get("MAIL_PASSWORD"))

    def load_settings(self) -> dict[str, str]:
        path = self.folder / "mail.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def save_settings(self, values: dict[str, str]) -> None:
        (self.folder / "mail.json").write_text(json.dumps(values))

    def apply_credentials(self, values: dict[str, str]) -> None:
        self.applied = dict(values)

    async def on_switched_off(self) -> None:
        """What the channel itself stops when its main switch goes off; the test counts the runs."""
        self.switched_off += 1

    async def listener_loop(self) -> None:
        return None


class _Chat(_Mail):
    """A channel that always answers: its listener goes with its switch."""

    name = "chat"
    always_reply = True


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps({"ui_language": "de"}))
    monkeypatch.setattr(settings, "SETTINGS_FILE", settings_file)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    (tmp_path / ".env").write_text("")
    (tmp_path / "i18n.json").write_text(json.dumps({"error_row_without_name": {"de": "Eine Zeile braucht einen Namen.", "en": "A row needs a name."},
                                                "error_key_without_secret": {"de": "Ein Schlüssel braucht ein Geheimnis.", "en": "A key needs a secret."}}))
    hub = _Hub()
    channels = {"mail": _Mail(tmp_path), "chat": _Chat(tmp_path)}
    monkeypatch.setattr(plugin_background, "message_hub", hub)
    monkeypatch.setattr(plugin_background, "discover_tools", list)       # no real plugin's background part starts here
    monkeypatch.setattr(plugin_background, "_core_parts", dict)          # nor the core's loop (test_scheduler_paused)
    monkeypatch.setattr(plugin_background, "all_channels", lambda: dict(channels))
    monkeypatch.setattr(plugin_registry, "get_tool_plugin", lambda name: None)
    # The stand-ins have no folder with an i18n.json: their names come from here.
    monkeypatch.setattr(plugin_admin, "plugin_display_name", lambda plugin, lang: str(plugin.name).title())
    monkeypatch.setattr(plugin_admin, "plugin_description", lambda plugin, lang: "")
    monkeypatch.setattr(plugin_admin, "load_plugin_i18n", lambda folder: {})
    switched_off: set[str] = {"wetter"}
    monkeypatch.setattr(plugin_registry, "all_channels", lambda: dict(channels))
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channels.get(name))
    monkeypatch.setattr(plugin_registry, "list_all_plugins", lambda: [
        {"name": name, "display_de": name.title(), "display_en": name.title(), "description_de": "", "description_en": "",
         "file": name, "type": "tool",
         "enabled": "" if name in switched_off else "1", "has_credentials": ""} for name in ("rechner", "wetter")
    ])
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: name not in switched_off)
    def enable(name: str) -> bool:
        switched_off.discard(name)
        return True

    def disable(name: str) -> bool:
        switched_off.add(name)
        return True

    monkeypatch.setattr(plugin_registry, "enable_plugin", enable)
    monkeypatch.setattr(plugin_registry, "disable_plugin", disable)
    for key in ("MAIL_USER", "MAIL_PASSWORD", "MAIL_MODE", "MAIL_PORT", "MAIL_SIMILARITY", "MAIL_MINUTES"):
        monkeypatch.setenv(key, "")      # recorded: whatever the code sets goes again after the test
        monkeypatch.delenv(key)
    yield {"hub": hub, "channels": channels, "off": switched_off, "env": tmp_path / ".env", "settings": settings_file}


def test_the_tool_plugins_are_listed_by_the_name_shown(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    # The folder "printer" shows as "Typographus", "research" as "Investigatio": sorted by folder, the list was out of order.
    monkeypatch.setattr(plugin_registry, "list_all_plugins", lambda: [
        {"name": name, "display_de": label, "display_en": label, "description_de": "", "description_en": "",
         "file": name, "type": "tool", "enabled": "1", "has_credentials": ""}
        for name, label in (("printer", "Typographus"), ("research", "Investigatio"), ("sandbox", "laboratorium"))
    ])
    assert [row.label for row in plugin_admin.tools("de")] == ["Investigatio", "laboratorium", "Typographus"]


def test_a_tool_plugin_switches_by_its_marker(world: dict[str, Any]) -> None:
    asyncio.run(plugin_admin.set_tool("wetter", True))
    asyncio.run(plugin_admin.set_tool("rechner", False))
    assert world["off"] == {"rechner"}
    assert [(row.name, row.enabled) for row in plugin_admin.tools("de")] == [("rechner", False), ("wetter", True)]
    with pytest.raises(Missing):
        asyncio.run(plugin_admin.set_tool("gibt-es-nicht", True))


def test_two_channels_switched_at_once_both_keep_their_switch(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import time

    os.environ["MAIL_PASSWORD"] = "geheim"
    real = plugin_admin._channel_settings

    def slow(*args: Any) -> Any:
        found = real(*args)
        time.sleep(0.05)   # the window between reading the switches and writing them
        return found

    monkeypatch.setattr(plugin_admin, "_channel_settings", slow)
    threads = [threading.Thread(target=lambda name=name: asyncio.run(plugin_admin.set_channel(name, listener=True))) for name in ("mail", "chat")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    toggles = json.loads(settings.SETTINGS_FILE.read_text())[plugin_admin.CHANNEL_TOGGLES]
    assert toggles == {"mail": {"listener": True}, "chat": {"listener": True}}


def test_a_channel_listens_by_its_own_switch_or_with_its_main_switch(world: dict[str, Any]) -> None:
    with pytest.raises(Conflict):                          # not set up yet: the form first
        asyncio.run(plugin_admin.set_channel("mail", monitor=True))
    os.environ["MAIL_PASSWORD"] = "geheim"
    asyncio.run(plugin_admin.set_channel("mail", monitor=True))
    assert world["hub"].running == set()                   # on, but its listener has a switch of its own
    asyncio.run(plugin_admin.set_channel("mail", listener=True, auto_reply=True, tier=2))
    assert world["hub"].running == {"mail"}
    asyncio.run(plugin_admin.set_channel("chat", monitor=True))
    assert world["hub"].running == {"mail", "chat"}        # always answers: listens with the main switch
    asyncio.run(plugin_admin.set_channel("chat", monitor=False))
    assert world["hub"].running == {"mail"}
    rows = {row.name: row for row in plugin_admin.channels("de")}
    assert (rows["mail"].monitor, rows["mail"].listener, rows["mail"].auto_reply, rows["mail"].tier) == (True, True, True, 2)
    with pytest.raises(Invalid):
        asyncio.run(plugin_admin.set_channel("mail", tier=9))


def test_switching_a_channel_off_runs_its_own_hook(world: dict[str, Any]) -> None:
    """Off means off at once: the channel's own ``on_switched_off`` runs when its main switch goes off — only then,
    not for another switch and not when it was already off (it has nothing left to stop)."""
    os.environ["MAIL_PASSWORD"] = "geheim"
    mail, chat = world["channels"]["mail"], world["channels"]["chat"]
    asyncio.run(plugin_admin.set_channel("mail", monitor=False))       # was off already: nothing to stop
    assert mail.switched_off == 0
    asyncio.run(plugin_admin.set_channel("mail", monitor=True))
    assert mail.switched_off == 0
    asyncio.run(plugin_admin.set_channel("mail", listener=True))       # another switch: not the main one
    assert mail.switched_off == 0
    asyncio.run(plugin_admin.set_channel("mail", monitor=False))
    assert mail.switched_off == 1
    asyncio.run(plugin_admin.set_channel("chat", monitor=True, listener=True))
    asyncio.run(plugin_admin.set_channel("chat", monitor=False))
    assert chat.switched_off == 1


def test_the_form_never_sends_a_password_and_an_empty_one_keeps_it(world: dict[str, Any]) -> None:
    asyncio.run(plugin_admin.save_form("mail", {"MAIL_USER": "aifred", "MAIL_PASSWORD": "geheim", "MAIL_MODE": "pop"}))
    shown = {field.key: field for field in plugin_admin.form("mail", "de").fields}
    assert (shown["MAIL_USER"].value, shown["MAIL_PASSWORD"].value, shown["MAIL_PASSWORD"].is_set) == ("aifred", "", True)
    assert shown["MAIL_MODE"].value == "pop" and shown["MAIL_MODE"].options == [("imap", "IMAP"), ("pop", "POP")]
    assert "MAIL_PASSWORD=" in world["env"].read_text() and json.loads((world["env"].parent / "mail.json").read_text()) == {"MAIL_MODE": "pop", "MAIL_PORT": "", "MAIL_SIMILARITY": "", "MAIL_MINUTES": ""}
    asyncio.run(plugin_admin.save_form("mail", {"MAIL_USER": "aifred", "MAIL_PASSWORD": "", "MAIL_MODE": "imap"}))
    assert os.environ["MAIL_PASSWORD"] == "geheim" and world["channels"]["mail"].applied["MAIL_PASSWORD"] == "geheim"
    assert world["hub"].running == {"mail"}                # a saved channel is on: by its main switch, no marker
    with pytest.raises(Invalid):
        asyncio.run(plugin_admin.save_form("mail", {"MAIL_MODE": "smtp"}))
    with pytest.raises(Invalid):
        asyncio.run(plugin_admin.save_form("mail", {"FREMD": "x"}))
    with pytest.raises(Missing):
        plugin_admin.form("wetter", "de")


def test_saving_the_form_switches_the_channel_on_without_a_marker(world: dict[str, Any]) -> None:
    """Only the main switch (``monitor``) switches a channel on: the form writes its credentials and no ``*_ENABLED``."""
    asyncio.run(plugin_admin.save_form("mail", {"MAIL_PASSWORD": "geheim"}))
    assert "MAIL_ENABLED" not in os.environ
    assert "MAIL_ENABLED" not in world["env"].read_text()
    rows = {row.name: row for row in plugin_admin.channels("de")}
    assert rows["mail"].monitor is True


def test_the_page_lists_switches_and_fills_the_form(world: dict[str, Any]) -> None:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import sign_username
    from aifred.lib.auth import USERNAME_COOKIE_NAME

    with TestClient(api_app) as client:
        client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        listed = client.get("/plugins").json()
        assert [tool["name"] for tool in listed["tools"]] == ["rechner", "wetter"]
        assert [channel["tier"] for channel in listed["channels"]] == [1, 1] and listed["tiers"][0]["label"].startswith("T0 — ")
        assert listed["film_folders"] == upload_files.film_folders()   # the frontend's films (test_film_folders.py)
        assert client.put("/plugins/tools/wetter", json={"enabled": True}).json()["tools"][1]["enabled"] is True
        assert client.patch("/plugins/channels/mail", json={"monitor": True}).status_code == 409
        saved = client.put("/plugins/mail/form", json={"values": {"MAIL_USER": "a", "MAIL_PASSWORD": "b", "MAIL_MODE": "imap"}}).json()
        assert [field["value"] for field in saved["fields"]] == ["a", "", "imap", "", "", ""] and saved["fields"][1]["is_set"]
        assert client.get("/plugins/wetter/form").status_code == 404


def test_every_switch_tells_the_open_pages_the_plugins_changed(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[str] = []
    monkeypatch.setattr(browser_push, "notify_changed", told.append)
    asyncio.run(plugin_admin.set_tool("wetter", True))
    assert told == ["plugins"]
    asyncio.run(plugin_admin.set_tool("wetter", True))      # already on: nothing changed, nobody is told
    assert told == ["plugins"]
    os.environ["MAIL_PASSWORD"] = "geheim"
    asyncio.run(plugin_admin.set_channel("mail", monitor=True))
    assert told == ["plugins", "plugins"]


def test_the_form_shows_a_plugin_table_with_its_rows(world: dict[str, Any]) -> None:
    table = plugin_admin.form("mail", "de").tables[0]
    assert (table.key, table.label, [(c.key, c.label, c.is_number) for c in table.columns], table.rows) == (
        "things", "Dinge", [("name", "Name", False), ("limit", "Grenze", True)], [{"name": "a", "limit": 1}])


def test_a_table_column_with_options_goes_to_the_form_with_translated_labels(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A dropdown cell like a dropdown field: the (value, label) pairs go over the API, the labels translated from the
    plugin's i18n.json (a plain-text label stays as written); a column without options is a text cell."""
    monkeypatch.setattr(plugin_admin, "load_plugin_i18n", lambda folder: {"IMAP": {"de": "Postfach abrufen", "en": "Fetch the mailbox"}})
    for lang, second in (("de", "Postfach abrufen"), ("en", "Fetch the mailbox")):
        (routes,) = [table for table in plugin_admin.form("mail", lang).tables if table.key == "routes"]
        assert [(column.key, column.options) for column in routes.columns] == [
            ("target", [("imap", second), ("pop", "POP")]), ("note", []),
        ]


def test_the_tables_are_saved_with_the_form_and_a_refused_row_stops_everything(world: dict[str, Any]) -> None:
    values = {"MAIL_USER": "aifred", "MAIL_PASSWORD": "geheim", "MAIL_MODE": "pop"}
    asyncio.run(plugin_admin.save_form("mail", values, {"things": [{"name": "b", "limit": 2.5}]}))
    assert world["channels"]["mail"].rows == [{"name": "b", "limit": 2.5}]
    with pytest.raises(Invalid):
        asyncio.run(plugin_admin.save_form("mail", {**values, "MAIL_USER": "anders"}, {"things": [{"name": "", "limit": 1}]}))
    assert world["channels"]["mail"].rows == [{"name": "b", "limit": 2.5}] and os.environ["MAIL_USER"] == "aifred"      # nothing else was written
    with pytest.raises(Invalid):
        asyncio.run(plugin_admin.save_form("mail", values, {"fremd": []}))
    with pytest.raises(Invalid):
        asyncio.run(plugin_admin.save_form("mail", values, {"things": [{"name": "c", "fremd": 1}]}))


def test_the_page_saves_a_table_and_says_why_a_row_is_refused(world: dict[str, Any]) -> None:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    with TestClient(api_app) as client:
        client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        values = {"MAIL_USER": "a", "MAIL_PASSWORD": "b", "MAIL_MODE": "imap"}
        saved = client.put("/plugins/mail/form", json={"values": values, "tables": {"things": [{"name": "x", "limit": 3}]}}).json()
        assert saved["tables"][0]["rows"] == [{"name": "x", "limit": 3}] and saved["tables"][0]["columns"][1]["is_number"] is True
        assert client.get("/plugins/mail/form").json()["tables"][0]["rows"] == [{"name": "x", "limit": 3}]
        refused = client.put("/plugins/mail/form", json={"values": values, "tables": {"things": [{"name": "", "limit": 3}]}})
        assert refused.status_code == 422 and "Name" in refused.json()["detail"]


def test_a_password_column_never_reaches_the_browser_and_the_view_says_which_rows_hold_one(world: dict[str, Any]) -> None:
    table = plugin_admin.form("mail", "de").tables[1]
    assert [(c.key, c.is_password) for c in table.columns] == [("name", False), ("secret", True)]
    assert table.rows == [{"name": "orc", "secret": ""}, {"name": "hermes", "secret": ""}]
    assert table.stored == [["secret"], []]
    assert "geheim-orc" not in repr(plugin_admin.form("mail", "de"))
    assert world["channels"]["mail"].keys[0]["secret"] == "geheim-orc"      # the plugin's own rows were not blanked


def test_an_empty_password_cell_reaches_the_plugin_to_keep_the_stored_one(world: dict[str, Any]) -> None:
    values = {"MAIL_USER": "aifred", "MAIL_PASSWORD": "geheim", "MAIL_MODE": "pop"}
    new_rows: dict[str, list[TableRow]] = {"keys": [{"name": "orc", "secret": ""}, {"name": "hermes", "secret": "neu-hermes"}]}
    asyncio.run(plugin_admin.save_form("mail", values, new_rows))
    assert world["channels"]["mail"].keys == [{"name": "orc", "secret": "geheim-orc"}, {"name": "hermes", "secret": "neu-hermes"}]
    with pytest.raises(Invalid) as refused:       # a new row without a password: the plugin refuses, the reason names no password
        asyncio.run(plugin_admin.save_form("mail", values, {"keys": [{"name": "neu", "secret": ""}]}))
    assert str(refused.value) == "A key needs a secret."
    assert "geheim-orc" not in str(refused.value)


def test_the_page_never_sends_a_password_of_a_table(world: dict[str, Any]) -> None:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    with TestClient(api_app) as client:
        client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        answer = client.get("/plugins/mail/form")
        assert "geheim-orc" not in answer.text
        keys = answer.json()["tables"][1]
        assert keys["rows"] == [{"name": "orc", "secret": ""}, {"name": "hermes", "secret": ""}]
        assert keys["stored"] == [["secret"], []] and keys["columns"][1]["is_password"] is True
        values = {"MAIL_USER": "a", "MAIL_PASSWORD": "b", "MAIL_MODE": "imap"}
        saved = client.put("/plugins/mail/form", json={"values": values, "tables": {"keys": [{"name": "orc", "secret": "tauschen"}]}})
        assert saved.status_code == 200 and "tauschen" not in saved.text and saved.json()["tables"][1]["stored"] == [["secret"]]


# ── A number field: refused with the reason, shown with its bounds ───────────────────────────────────────────────


MAIL_VALUES = {"MAIL_USER": "aifred", "MAIL_PASSWORD": "geheim", "MAIL_MODE": "pop"}


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("MAIL_PORT", "peuqui", "keine Zahl"),          # what the browser's autofill wrote into the port
    ("MAIL_PORT", "nan", "keine Zahl"),
    ("MAIL_PORT", "12.5", "keine ganze Zahl"),
    ("MAIL_PORT", "0", "zwischen 1 und 65.535"),
    ("MAIL_PORT", "70000", "zwischen 1 und 65.535"),
    ("MAIL_SIMILARITY", "1.5", "zwischen 0 und 1"),
    ("MAIL_MINUTES", "-1", "mindestens 0"),
])
def test_a_number_field_refuses_a_wrong_value_with_its_name_and_the_reason(world: dict[str, Any], field: str, value: str, reason: str) -> None:
    with pytest.raises(Invalid) as refused:
        asyncio.run(plugin_admin.save_form("mail", {**MAIL_VALUES, field: value}))
    message = refused.value.message("de")
    assert value in message and reason in message and {"MAIL_PORT": "Port", "MAIL_SIMILARITY": "Ähnlichkeit", "MAIL_MINUTES": "Minuten"}[field] in message
    assert "MAIL_USER" not in os.environ and not world["hub"].running      # nothing was written, no listener started


def test_a_number_field_takes_a_number_within_its_bounds_or_nothing(world: dict[str, Any]) -> None:
    asyncio.run(plugin_admin.save_form("mail", {**MAIL_VALUES, "MAIL_PORT": "9777", "MAIL_SIMILARITY": "0.75", "MAIL_MINUTES": "10.5"}))
    assert (os.environ["MAIL_PORT"], os.environ["MAIL_SIMILARITY"], os.environ["MAIL_MINUTES"]) == ("9777", "0.75", "10.5")
    asyncio.run(plugin_admin.save_form("mail", {**MAIL_VALUES, "MAIL_PORT": "", "MAIL_SIMILARITY": "", "MAIL_MINUTES": ""}))      # empty: the plugin's default
    assert os.environ["MAIL_PORT"] == ""


def test_the_form_tells_a_number_fields_bounds(world: dict[str, Any]) -> None:
    shown = {field.key: field for field in plugin_admin.form("mail", "de").fields}
    assert shown["MAIL_PORT"].number == NumberRange(1, 65535, integer=True) and shown["MAIL_USER"].number is None


def test_a_field_has_one_explanation_its_hint_and_no_tooltip(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """``<label_key>_hint`` is the only explanation of a field (the form's light bulb shows it); a ``_tooltip`` key is not read."""
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    monkeypatch.setattr(plugin_admin, "load_plugin_i18n", lambda folder: {
        "Port_hint": {"de": "Der Port des Servers.", "en": "The server's port."},
        "Benutzer_tooltip": {"de": "Ein alter Tooltip.", "en": "An old tooltip."}})
    shown = {field.key: field for field in plugin_admin.form("mail", "de").fields}
    assert shown["MAIL_PORT"].hint == "Der Port des Servers." and shown["MAIL_USER"].hint == ""
    assert not hasattr(shown["MAIL_PORT"], "tooltip")
    with TestClient(api_app) as client:
        client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        sent = next(field for field in client.get("/plugins/mail/form").json()["fields"] if field["key"] == "MAIL_PORT")
    assert sent["hint"] == "Der Port des Servers." and "tooltip" not in sent


def test_the_page_says_why_a_number_is_refused(world: dict[str, Any]) -> None:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    with TestClient(api_app) as client:
        client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        refused = client.put("/plugins/mail/form", json={"values": {**MAIL_VALUES, "MAIL_PORT": "peuqui"}})
        assert refused.status_code == 422 and "Port" in refused.json()["detail"] and "peuqui" in refused.json()["detail"]
        port = next(field for field in client.get("/plugins/mail/form").json()["fields"] if field["key"] == "MAIL_PORT")
        assert port["number"] == {"minimum": 1, "maximum": 65535, "integer": True}


# ── A plugin's read-only status list ─────────────────────────────────────────────────────────────────────────────


def test_the_form_carries_the_plugins_status_list(world: dict[str, Any]) -> None:
    (status,) = plugin_admin.form("mail", "de").status
    assert (status.key, status.label, [(c.label, c.is_time) for c in status.columns], status.rows) == (
        "connections", "Verbindungen", [("Rechner", False), ("Seit", True), ("Beschäftigt", False)],
        [{"host": "10.0.0.5", "since": "2026-11-30T20:15:00+01:00", "busy": False}])


def test_the_status_endpoint_reads_the_list_anew_for_a_logged_in_user_only(world: dict[str, Any]) -> None:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    with TestClient(api_app) as client:
        assert client.get("/plugins/mail/status").status_code == 403      # no login cookie
        client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
        world["channels"]["mail"].connections = [{"host": "10.0.0.9", "since": "2026-11-30T21:00:00+01:00", "busy": True}]
        (status,) = client.get("/plugins/mail/status").json()
        assert status["rows"] == [{"host": "10.0.0.9", "since": "2026-11-30T21:00:00+01:00", "busy": True}]
        assert client.get("/plugins/mail/form").json()["status"][0]["rows"] == status["rows"]
        assert client.get("/plugins/wetter/status").status_code == 404
