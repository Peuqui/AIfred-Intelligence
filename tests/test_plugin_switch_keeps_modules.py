"""Switching a tool plugin keeps every plugin's modules (Peuqui 01.12.2026, finding 1 of the review of 5c-4): until
then each switch of any tool plugin removed all modules under ``aifred.plugins.tools`` from ``sys.modules``, and the
next import built a second copy of a plugin's state (Vigilantia's watcher, frame hub, face detector and face crop
store, the player's manager, index and library) beside the one the mounted endpoints and running parts still held:
two camera connections, a second face worker on a card, a playback the player's stop no longer reached.

The markers are set in a tree in tmp (``_plugins_root``); the modules are the real ones."""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from aifred.lib import plugin_registry

SWITCHED = ("calculator", "vigilantia", "audio_player")


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The folders of the switched plugins with their package marker, in tmp; the registry's lists forgotten before
    and after (the next test finds the real tree)."""
    tools = tmp_path / "tools"
    for name in SWITCHED:
        (tools / name).mkdir(parents=True)
        (tools / name / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(plugin_registry, "_plugins_root", lambda: tmp_path)
    plugin_registry._forget_tool_lists()
    yield tmp_path
    plugin_registry._forget_tool_lists()


def _state() -> dict[str, Any]:
    """Each module of the plugins and the objects its state lives in."""
    from aifred.plugins.tools.audio_player import audio_index, audio_manager, library
    from aifred.plugins.tools.vigilantia import face_crop_store, frame_hub, vision_watcher
    from aifred.plugins.tools.vigilantia.vision_filters import face_detect

    getters: dict[str, Callable[[], object]] = {
        "watcher": vision_watcher.get_default_watcher, "hub": frame_hub.get_default_hub,
        "detector": face_detect.get_default_detector, "face crops": face_crop_store.get_default_store,
        "player": lambda: audio_manager.audio_manager, "index": lambda: audio_index.audio_index,
        "library": lambda: library.PLAYER_LIBRARY,
    }
    modules = {name: module for name, module in sys.modules.items() if name.startswith("aifred.plugins.tools.")}
    return {"modules": modules, **{name: getter() for name, getter in getters.items()}}


@pytest.mark.parametrize("name", SWITCHED)
def test_switching_a_plugin_off_and_on_keeps_every_plugins_state(tree: Path, name: str) -> None:
    before = _state()
    assert plugin_registry.disable_plugin(name) and not plugin_registry.is_plugin_enabled(name)
    assert plugin_registry.enable_plugin(name) and plugin_registry.is_plugin_enabled(name)
    after = _state()
    assert after["modules"].keys() >= before["modules"].keys()
    assert [module for module, loaded in before["modules"].items() if after["modules"][module] is not loaded] == []
    assert [part for part in before if part != "modules" and after[part] is not before[part]] == []
