"""The registry makes its lists known only when they are complete: while ``discover_tools`` or the channel discovery
still imports plugins, a call from elsewhere (another thread) finds the old state, never half a list (before: the
cache was set to an empty list first and filled afterwards)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aifred.lib import plugin_registry
from aifred.lib.plugin_base import BaseChannel


def _packages(base: Path, *names: str) -> None:
    base.mkdir(parents=True)
    (base / "__init__.py").write_text("", encoding="utf-8")
    for name in names:
        (base / name).mkdir()
        (base / name / "__init__.py").write_text("", encoding="utf-8")


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _packages(tmp_path / "tools", "alpha", "beta")
    _packages(tmp_path / "channels", "gamma_channel", "delta_channel")
    monkeypatch.setattr(plugin_registry, "_plugins_root", lambda: tmp_path)
    return tmp_path


class _Tool:
    def __init__(self, name: str) -> None:
        self.name = name

    def is_available(self) -> bool:
        return True

    def get_tools(self, ctx: Any) -> list[Any]:
        return []

    def get_prompt_instructions(self, lang: str, granted_tools: set[str]) -> str:
        return ""

    def get_ui_status(self, tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
        return ""


def test_the_tool_list_is_known_only_when_complete(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "_tools", None)
    seen: list[object] = []

    def load(name: str, package: str | None = None) -> object:
        seen.append(plugin_registry._tools)          # what a call from elsewhere would find now
        return SimpleNamespace(plugin=_Tool(name.rsplit(".", 1)[-1]))

    monkeypatch.setattr(plugin_registry.importlib, "import_module", load)
    found = plugin_registry.discover_tools()
    assert seen == [None, None]
    assert [plugin.name for plugin in found] == ["alpha", "beta"] and plugin_registry._tools is found


def test_the_list_of_every_tool_plugin_is_known_only_when_complete_and_then_kept(
    tree: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``tool_plugins_on_or_off`` (on or off; the path tables ask for it at every path): built aside, made known when
    complete, and then kept until the next switch (``_reload_tools``) instead of importing every plugin again."""
    monkeypatch.setattr(plugin_registry, "_tools_on_or_off", None)
    seen: list[object] = []

    def load(name: str, package: str | None = None) -> object:
        seen.append(plugin_registry._tools_on_or_off)          # what a call from elsewhere would find now
        return SimpleNamespace(plugin=_Tool(name.rsplit(".", 1)[-1]))

    monkeypatch.setattr(plugin_registry.importlib, "import_module", load)
    found = plugin_registry.tool_plugins_on_or_off()
    assert seen == [None, None]
    assert [plugin.name for plugin in found] == ["alpha", "beta"] and plugin_registry._tools_on_or_off is found
    assert plugin_registry.tool_plugins_on_or_off() is found and len(seen) == 2     # kept: nothing imported again


def test_the_channels_are_known_only_when_complete(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before: dict[str, BaseChannel] = {}
    monkeypatch.setattr(plugin_registry, "_channels", before)
    monkeypatch.setattr(plugin_registry, "_channels_discovered", False)
    seen: list[tuple[bool, int]] = []

    def load(name: str, package: str | None = None) -> object:
        seen.append((plugin_registry._channels_discovered, len(plugin_registry._channels)))
        return object()

    monkeypatch.setattr(plugin_registry.importlib, "import_module", load)
    plugin_registry._discover_channels()
    assert seen == [(False, 0), (False, 0)]
    assert plugin_registry._channels_discovered is True


# A switch while a list is being built (5c-2a, finding A2): another thread switches a plugin (``_reload_tools``) while
# this one still imports; before, the builder then made its list of before the switch known again, and the switch did
# not reach the tools until the next one.


def _switch_once_while_importing(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    switched: list[bool] = []

    def load(name: str, package: str | None = None) -> object:
        if not switched:
            switched.append(True)
            plugin_registry._reload_tools()            # the other thread's switch, in the middle of the build
        return SimpleNamespace(plugin=_Tool(name.rsplit(".", 1)[-1]))

    monkeypatch.setattr(plugin_registry.importlib, "import_module", load)
    for name, module in [(k, v) for k, v in sys.modules.items() if k.startswith("aifred.plugins.tools.")]:
        monkeypatch.setitem(sys.modules, name, module)   # the reload drops this process's tool modules: back after


def test_a_tool_list_built_across_a_switch_is_not_kept(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "_tools", None)
    monkeypatch.setattr(plugin_registry, "_tools_on_or_off", None)
    _switch_once_while_importing(monkeypatch)
    built_across = plugin_registry.discover_tools()
    assert [plugin.name for plugin in built_across] == ["alpha", "beta"]           # the caller gets it all the same
    assert plugin_registry._tools is not built_across and plugin_registry._tools is not None   # the switch's own


def test_a_list_of_every_tool_plugin_built_across_a_switch_is_not_kept(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "_tools", None)
    monkeypatch.setattr(plugin_registry, "_tools_on_or_off", None)
    _switch_once_while_importing(monkeypatch)
    built_across = plugin_registry.tool_plugins_on_or_off()
    assert [plugin.name for plugin in built_across] == ["alpha", "beta"]
    assert plugin_registry._tools_on_or_off is None                                # the next call builds it anew

