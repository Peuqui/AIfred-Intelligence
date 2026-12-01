"""The describer list is core (the chat's image describer): it lives in settings.json and never in the settings of
the camera plugin, so it is read and written whether that plugin is on, off or missing (5c-1, 01.12.2026)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from aifred.lib import describer_list, plugin_registry, settings, vision_settings
from aifred.lib.describer_list import LOCAL, MAIN, Entry

OLD_LIST = [{"source": MAIN, "enabled": False}, {"source": LOCAL, "enabled": False}]


@pytest.fixture(params=["off", "missing"])
def camera_plugin(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The camera plugin switched off with a list in its own settings (where it was kept before), or missing
    altogether (its folder is not there). Returns the path of its settings file."""
    monkeypatch.setattr(plugin_registry, "is_plugin_enabled", lambda name: False)
    if request.param == "missing":
        path = tmp_path / "gone" / "settings.json"
    else:
        path = tmp_path / "plugin_settings.json"
        path.write_text(json.dumps({"describers": OLD_LIST}))
    monkeypatch.setattr(vision_settings, "VISION_SETTINGS_PATH", path)
    return path


def test_the_list_is_read_and_written_in_the_core_settings_whatever_the_plugin(camera_plugin: Path) -> None:
    before = camera_plugin.read_text() if camera_plugin.exists() else None
    assert describer_list.stored() == list(describer_list.DEFAULT)      # the plugin's old list is not read

    chosen = [Entry(MAIN, True), Entry(LOCAL, False)]
    describer_list.save(chosen)

    assert describer_list.stored() == chosen
    assert json.loads(settings.SETTINGS_FILE.read_text())["describers"] == [entry.as_json() for entry in chosen]
    assert (camera_plugin.read_text() if camera_plugin.exists() else None) == before     # the plugin's file untouched


# ── scripts/migrate_describers_to_core.py ────────────────────────────────


def _script() -> ModuleType:
    path = Path(__file__).resolve().parent.parent / "scripts" / "migrate_describers_to_core.py"
    spec = importlib.util.spec_from_file_location("migrate_describers_to_core", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def plugin_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "plugin_settings.json"
    path.write_text(json.dumps({"describers": OLD_LIST, "vision_mode": "on-demand"}))
    monkeypatch.setattr(vision_settings, "VISION_SETTINGS_PATH", path)
    settings.SETTINGS_FILE.write_text(json.dumps({"ui_language": "de"}))
    return path


def test_the_script_moves_the_list_and_keeps_everything_else(plugin_file: Path) -> None:
    assert _script().migrate(dry_run=False) == OLD_LIST
    assert json.loads(settings.SETTINGS_FILE.read_text()) == {"ui_language": "de", "describers": OLD_LIST}
    assert json.loads(plugin_file.read_text()) == {"vision_mode": "on-demand"}
    assert describer_list.stored() == describer_list.parse(OLD_LIST)
    assert "describers" in json.loads((plugin_file.parent / "plugin_settings.json.bak-describers").read_text())


def test_a_dry_run_writes_nothing(plugin_file: Path) -> None:
    plugin_before, core_before = plugin_file.read_text(), settings.SETTINGS_FILE.read_text()
    assert _script().migrate(dry_run=True) == OLD_LIST
    assert (plugin_file.read_text(), settings.SETTINGS_FILE.read_text()) == (plugin_before, core_before)
    assert sorted(path.name for path in plugin_file.parent.iterdir() if "bak" in path.name) == []


def test_the_script_stops_when_the_core_already_holds_a_list(plugin_file: Path) -> None:
    settings.SETTINGS_FILE.write_text(json.dumps({"describers": [{"source": LOCAL, "enabled": True}]}))
    plugin_before, core_before = plugin_file.read_text(), settings.SETTINGS_FILE.read_text()
    with pytest.raises(SystemExit, match="already holds"):
        _script().migrate(dry_run=False)
    assert (plugin_file.read_text(), settings.SETTINGS_FILE.read_text()) == (plugin_before, core_before)


def test_a_malformed_list_is_not_moved(plugin_file: Path) -> None:
    plugin_file.write_text(json.dumps({"describers": [{"source": LOCAL}]}))
    with pytest.raises(ValueError, match="malformed"):
        _script().migrate(dry_run=False)
    assert "describers" not in json.loads(settings.SETTINGS_FILE.read_text())


def test_without_a_list_there_is_nothing_to_move(plugin_file: Path) -> None:
    plugin_file.write_text(json.dumps({"vision_mode": "on-demand"}))
    assert _script().migrate(dry_run=False) is None
    assert json.loads(settings.SETTINGS_FILE.read_text()) == {"ui_language": "de"}
