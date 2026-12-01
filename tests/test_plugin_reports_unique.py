"""What tool plugins report to the core must be unique, or it would be chance which one the core takes: two media
libraries, a file area two plugins bring, a plugin's area with a name of the core's are errors that name plugin and
name. Besides: the media library follows the real switch (the ``.disabled`` marker the Plugin Manager sets) and the
plugin's ``is_available``; an area of a plugin that is missing is unknown (404)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import file_areas, plugin_registry
from aifred.lib.file_areas import ACTIONS, FileArea
from aifred.lib.media_library import media_library
from aifred.lib.user_error import Missing
from aifred.plugins.tools import audio_player


@dataclass
class _Plugin:
    name: str
    media_library: object | None = None
    file_areas: dict[str, FileArea] = field(default_factory=dict)
    available: bool = True

    def is_available(self) -> bool:
        return self.available


def _area(root: str) -> FileArea:
    return FileArea(lambda: root, ACTIONS)


def test_two_media_libraries_are_an_error_naming_both(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_registry, "discover_tools", lambda: [_Plugin("radio", object()), _Plugin("jukebox", object())])
    with pytest.raises(RuntimeError, match="radio, jukebox"):
        media_library()


def test_a_library_of_a_plugin_that_is_not_available_is_not_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    library = object()
    plugin = _Plugin("radio", library, available=False)
    monkeypatch.setattr(plugin_registry, "discover_tools", lambda: [plugin])
    assert media_library() is None
    plugin.available = True
    assert media_library() is library


def test_the_library_follows_the_plugin_manager_s_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real switch: the marker in the plugin's folder (here a copy of the tree with only the player in it)."""
    tools = tmp_path / "tools"
    (tools / "audio_player").mkdir(parents=True)
    (tools / "__init__.py").write_text("", encoding="utf-8")
    (tools / "audio_player" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "channels").mkdir()
    monkeypatch.setattr(plugin_registry, "_plugins_root", lambda: tmp_path)
    monkeypatch.setattr(plugin_registry, "_tools", None)
    monkeypatch.setattr(plugin_registry, "_tools_on_or_off", None)
    # The reload without dropping this process's modules: both lists of tool plugins are forgotten as by a switch.
    monkeypatch.setattr(plugin_registry, "_reload_tools", plugin_registry._forget_tool_lists)

    assert media_library() is audio_player.plugin.media_library
    assert plugin_registry.disable_plugin("audio_player")
    assert (tools / "audio_player" / ".disabled").exists()
    assert media_library() is None
    assert plugin_registry.enable_plugin("audio_player")
    assert media_library() is audio_player.plugin.media_library


def _brought(monkeypatch: pytest.MonkeyPatch, *plugins: Any) -> None:
    monkeypatch.setattr(plugin_registry, "tool_plugins_on_or_off", lambda: list(plugins))
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: True)


def test_an_area_two_plugins_bring_is_an_error_naming_both(monkeypatch: pytest.MonkeyPatch) -> None:
    _brought(monkeypatch, _Plugin("radio", file_areas={"music": _area("/a")}), _Plugin("jukebox", file_areas={"music": _area("/b")}))
    with pytest.raises(RuntimeError, match="'music'.*'radio' and 'jukebox'"):
        file_areas.file_area("music", "ki")


@pytest.mark.parametrize("name", ["voices", "documents", "sandbox-x", "source-x"])
def test_a_plugin_s_area_with_a_name_of_the_core_s_is_an_error(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    _brought(monkeypatch, _Plugin("radio", file_areas={name: _area("/a")}))
    with pytest.raises(RuntimeError, match=f"'radio'.*'{name}'"):
        file_areas.file_area("voices", "ki")      # whatever is asked: the clash is found


def test_an_area_of_a_missing_plugin_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    _brought(monkeypatch, _Plugin("radio"))
    with pytest.raises(Missing):
        file_areas.file_area("audio", "ki")


def test_the_player_s_area_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    _brought(monkeypatch, audio_player.plugin)
    assert file_areas.file_area("audio", "ki") is not None
