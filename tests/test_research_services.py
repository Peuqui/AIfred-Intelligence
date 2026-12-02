"""The web search's services belong to the plugin ``research`` (Paket 8a, 02.12.2026): the SearXNG address is its
setting, not a fixed address in the code, and the plugin itself names its services at the server's start (before, the
core's ``aifred/__init__.py`` printed which search keys were loaded)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest

from aifred.plugins.tools.research import plugin as research_plugin
from aifred.plugins.tools.research import registry
from aifred.plugins.tools.research.config import SEARXNG_URL_DEFAULT, SEARXNG_URL_KEY
from aifred.plugins.tools.research.search_tools import MultiAPISearchTool, SearXNGSearchTool


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    stored: dict[str, str] = {}
    monkeypatch.setattr("aifred.lib.plugin_base.load_plugin_settings", lambda _file: stored)
    monkeypatch.setattr("aifred.lib.plugin_base.save_plugin_settings", lambda _file, values: stored.update(values))
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    registry.reset_tool_registry()
    yield stored
    registry.reset_tool_registry()


def _searxng_address() -> str:
    tool = registry.get_tool_registry().get("Multi-API Search")
    assert isinstance(tool, MultiAPISearchTool) and isinstance(tool.apis[0], SearXNGSearchTool)
    return tool.apis[0].base_url


def test_searxng_address_is_the_plugins_setting(settings: dict[str, str]) -> None:
    assert _searxng_address() == SEARXNG_URL_DEFAULT
    research_plugin._save_settings({SEARXNG_URL_KEY: "http://searx.example:9000/"})
    assert _searxng_address() == "http://searx.example:9000"


def test_the_form_offers_the_address(settings: dict[str, str]) -> None:
    fields = {field.env_key: field for field in research_plugin.credential_fields}
    assert fields[SEARXNG_URL_KEY].default == SEARXNG_URL_DEFAULT


def test_the_plugin_names_its_services_at_the_start(settings: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    logged: list[str] = []
    monkeypatch.setattr("aifred.lib.logging_utils.log_message", lambda message, category="info": logged.append(message))
    monkeypatch.setattr("aifred.lib.plugin_registry.is_plugin_enabled", lambda name: True)
    monkeypatch.setenv("TAVILY_API_KEY", "key")
    asyncio.run(research_plugin.on_startup())
    assert logged == ["🔍 Web search services: SearXNG, Tavily AI"]


def test_switched_off_it_names_nothing(settings: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    logged: list[str] = []
    monkeypatch.setattr("aifred.lib.logging_utils.log_message", lambda message, category="info": logged.append(message))
    monkeypatch.setattr("aifred.lib.plugin_registry.is_plugin_enabled", lambda name: False)
    asyncio.run(research_plugin.on_startup())
    assert logged == []
