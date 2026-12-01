"""The image model as a setting of the core (lib/image_model.py, 5c-2b): its mode and reserve in settings.json, the space
held by the reserve or by a plugin that is on and needs it (``needs_image_model``), its endpoints on the core's API
(they answer with every plugin off), and the one-time move of the old plugin keys
(scripts/migrate_image_model_to_core.py)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from starlette.testclient import TestClient

from aifred.lib import image_model, plugin_registry, settings, vision_prewarm, vision_routing, vision_settings


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, dict[str, Any]]:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import USERNAME_COOKIE_NAME, sign_username

    state: dict[str, Any] = {"on": [], "prewarms": 0}

    async def prewarm(**_kwargs: Any) -> bool:
        state["prewarms"] += 1
        return True

    monkeypatch.setattr(plugin_registry, "discover_tools", lambda: list(state["on"]))
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda _name: False)       # every plugin off
    monkeypatch.setattr(vision_prewarm, "prewarm_vlm", prewarm)
    monkeypatch.setattr(vision_routing, "settings_model", lambda role: "Vision-LLM-27B" if role == "vision" else "")
    client = TestClient(api_app)
    client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    return client, state


def test_the_setting_answers_with_every_plugin_off(world: tuple[TestClient, dict[str, Any]]) -> None:
    client, _state = world
    shown = client.get("/image-model").json()
    assert (shown["model"], shown["mode"], shown["reserve"], shown["held"], shown["needed_by"]) == (
        "Vision-LLM-27B", "on-demand", False, False, [])
    assert [mode["id"] for mode in shown["modes"]] == list(image_model.MODES)


def test_the_reserve_holds_the_space_and_live_then_loads_at_once(world: tuple[TestClient, dict[str, Any]]) -> None:
    client, state = world
    assert client.patch("/image-model", json={"mode": "live"}).json()["held"] is False
    assert state["prewarms"] == 0                                   # live without held space: nothing loads
    assert client.patch("/image-model", json={"reserve": True}).json()["held"] is True
    assert state["prewarms"] == 1                                   # held now, in live mode: it loads
    assert client.patch("/image-model", json={"reserve": True}).status_code == 200
    assert state["prewarms"] == 1                                   # nothing new took effect
    stored = json.loads(settings.SETTINGS_FILE.read_text())
    assert stored["image_model"] == {"mode": "live", "reserve": True}


def test_a_plugin_that_is_on_and_needs_it_holds_the_space_and_is_named(world: tuple[TestClient, dict[str, Any]]) -> None:
    from aifred.plugins.tools.vision import plugin as vision

    client, state = world
    state["on"] = [vision]
    shown = client.get("/image-model").json()
    assert shown["held"] is True and shown["reserve"] is False and shown["needed_by"] == ["Vigilantia"]
    assert image_model.space_held() is True
    state["on"] = []
    assert image_model.space_held() is False


def test_an_unknown_mode_is_refused_and_nothing_is_written(world: tuple[TestClient, dict[str, Any]]) -> None:
    client, _state = world
    assert client.patch("/image-model", json={"mode": "sometimes"}).status_code == 422
    assert client.patch("/image-model", json={"host": "elsewhere"}).status_code == 422    # not a field of the page
    assert not settings.SETTINGS_FILE.exists()


def test_vision_needs_the_image_model_while_it_is_on() -> None:
    """The plugin reports its need itself; the core asks only plugins that are on, so with it off nothing is held."""
    from aifred.plugins.tools.vision import plugin

    assert plugin.needs_image_model is True


# ── scripts/migrate_image_model_to_core.py ───────────────────────────────


def _script() -> ModuleType:
    path = Path(__file__).resolve().parent.parent / "scripts" / "migrate_image_model_to_core.py"
    spec = importlib.util.spec_from_file_location("migrate_image_model_to_core", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


OLD = {"vision_mode": "live", "vlm": {"num_ctx": 8192, "keep_alive": "1h", "host": "http://ollama.example:11434"}}


@pytest.fixture
def plugin_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "plugin_settings.json"
    path.write_text(json.dumps({**OLD, "vigilantia_armed": True}))
    monkeypatch.setattr(vision_settings, "VISION_SETTINGS_PATH", path)
    settings.SETTINGS_FILE.write_text(json.dumps({"ui_language": "de"}))
    return path


def _backups(plugin_file: Path) -> list[str]:
    return sorted(path.name for folder in {plugin_file.parent, settings.SETTINGS_FILE.parent}
                  for path in folder.iterdir() if "bak" in path.name)


def test_the_script_moves_mode_and_vlm_and_keeps_everything_else(plugin_file: Path) -> None:
    moved = _script().migrate(dry_run=False)
    expected = {"mode": "live", "num_ctx": 8192, "keep_alive": "1h", "host": "http://ollama.example:11434"}
    assert moved == expected
    assert json.loads(settings.SETTINGS_FILE.read_text()) == {"ui_language": "de", "image_model": expected}
    assert json.loads(plugin_file.read_text()) == {"vigilantia_armed": True}
    assert image_model.image_model() == image_model.ImageModel("live", False, "http://ollama.example:11434", "1h", 8192)
    assert json.loads((plugin_file.parent / "plugin_settings.json.bak-image-model").read_text())["vision_mode"] == "live"
    assert "settings.json.bak-image-model" in _backups(plugin_file)


def test_a_dry_run_writes_nothing(plugin_file: Path) -> None:
    before = plugin_file.read_text(), settings.SETTINGS_FILE.read_text()
    assert _script().migrate(dry_run=True)["mode"] == "live"
    assert (plugin_file.read_text(), settings.SETTINGS_FILE.read_text()) == before
    assert _backups(plugin_file) == []


def test_the_script_stops_when_the_core_already_holds_the_setting(plugin_file: Path) -> None:
    settings.SETTINGS_FILE.write_text(json.dumps({"image_model": {"mode": "on-demand"}}))
    before = plugin_file.read_text(), settings.SETTINGS_FILE.read_text()
    with pytest.raises(SystemExit, match="already holds"):
        _script().migrate(dry_run=False)
    assert (plugin_file.read_text(), settings.SETTINGS_FILE.read_text()) == before and _backups(plugin_file) == []


def test_an_unknown_mode_or_field_is_not_moved(plugin_file: Path) -> None:
    for broken in ({"vision_mode": "off"}, {"vlm": {"model": "old-field"}}):
        plugin_file.write_text(json.dumps(broken))
        with pytest.raises(SystemExit, match="cannot be moved"):
            _script().migrate(dry_run=False)
        assert json.loads(plugin_file.read_text()) == broken
    assert "image_model" not in json.loads(settings.SETTINGS_FILE.read_text()) and _backups(plugin_file) == []


def test_the_script_stops_when_the_core_settings_cannot_be_read(plugin_file: Path) -> None:
    settings.SETTINGS_FILE.write_text("{ not json")
    before = plugin_file.read_text()
    with pytest.raises(SystemExit, match="cannot be read"):
        _script().migrate(dry_run=False)
    assert plugin_file.read_text() == before and _backups(plugin_file) == []


def test_without_the_old_keys_there_is_nothing_to_move(plugin_file: Path) -> None:
    plugin_file.write_text(json.dumps({"vigilantia_armed": True}))
    assert _script().migrate(dry_run=False) is None
    assert json.loads(settings.SETTINGS_FILE.read_text()) == {"ui_language": "de"} and _backups(plugin_file) == []


def test_without_core_settings_the_script_starts_them(plugin_file: Path) -> None:
    settings.SETTINGS_FILE.unlink()
    assert _script().migrate(dry_run=False)["keep_alive"] == "1h"
    assert set(json.loads(settings.SETTINGS_FILE.read_text())) == {"image_model"}
    assert _backups(plugin_file) == ["plugin_settings.json.bak-image-model"]          # no core file to back up
