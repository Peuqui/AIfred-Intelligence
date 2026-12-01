"""The describer list is core (the chat's image describer): it lives in settings.json and never in the settings of
the camera plugin, so it is read and written whether that plugin is on, off or missing (5c-1, 01.12.2026)."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

import pytest

from aifred.lib import describer_list, settings
from aifred.plugins.tools.vigilantia import vision_settings
from aifred.lib.describer_list import LOCAL, MAIN, Entry

OLD_LIST = [{"source": MAIN, "enabled": False}, {"source": LOCAL, "enabled": False}]


@pytest.fixture(params=["off", "missing"])
def camera_plugin(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The camera plugin's settings holding a list (where it was kept before), or the plugin missing altogether (its
    folder is not there). The list never asks whether the plugin is on. Returns the path of its settings file."""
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

    describer_list.enable_entry(0, not describer_list.DEFAULT[0].enabled)
    chosen = describer_list.stored()
    assert chosen != list(describer_list.DEFAULT)

    assert describer_list.stored() == chosen
    assert json.loads(settings.SETTINGS_FILE.read_text())["describers"] == [entry.as_json() for entry in chosen]
    assert (camera_plugin.read_text() if camera_plugin.exists() else None) == before     # the plugin's file untouched


def test_two_entries_switched_at_once_both_stay_switched(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import time

    real = describer_list.matched

    def slow(entries: list[Entry], machines: list[object]) -> list[Entry]:
        matched = real(entries, machines)  # type: ignore[arg-type]
        time.sleep(0.05)   # the window between reading the list and writing it
        return matched

    monkeypatch.setattr(describer_list, "matched", slow)
    threads = [threading.Thread(target=describer_list.enable_entry, args=(index, False)) for index in (0, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [entry.enabled for entry in describer_list.stored()] == [False, False]


def test_saving_into_an_unreadable_settings_file_is_not_done() -> None:
    settings.SETTINGS_FILE.write_text("{ not json")
    with pytest.raises(settings.SettingsFileError):
        describer_list.enable_entry(0, True)
    assert settings.SETTINGS_FILE.read_text() == "{ not json"                            # never replaced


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


def _backups(plugin_file: Path) -> list[str]:
    return sorted(path.name for folder in {plugin_file.parent, settings.SETTINGS_FILE.parent}
                  for path in folder.iterdir() if "bak" in path.name)


def test_the_script_moves_the_list_and_keeps_everything_else(plugin_file: Path) -> None:
    assert _script().migrate(dry_run=False) == OLD_LIST
    assert json.loads(settings.SETTINGS_FILE.read_text()) == {"ui_language": "de", "describers": OLD_LIST}
    assert json.loads(plugin_file.read_text()) == {"vision_mode": "on-demand"}
    assert describer_list.stored() == describer_list.parse(OLD_LIST, settings.SETTINGS_FILE)
    assert "describers" in json.loads((plugin_file.parent / "plugin_settings.json.bak-describers").read_text())


def test_a_dry_run_writes_nothing(plugin_file: Path) -> None:
    plugin_before, core_before = plugin_file.read_text(), settings.SETTINGS_FILE.read_text()
    assert _script().migrate(dry_run=True) == OLD_LIST
    assert (plugin_file.read_text(), settings.SETTINGS_FILE.read_text()) == (plugin_before, core_before)
    assert _backups(plugin_file) == []


def test_the_script_stops_when_the_core_already_holds_a_list(plugin_file: Path) -> None:
    settings.SETTINGS_FILE.write_text(json.dumps({"describers": [{"source": LOCAL, "enabled": True}]}))
    plugin_before, core_before = plugin_file.read_text(), settings.SETTINGS_FILE.read_text()
    with pytest.raises(SystemExit, match="already holds"):
        _script().migrate(dry_run=False)
    assert (plugin_file.read_text(), settings.SETTINGS_FILE.read_text()) == (plugin_before, core_before)


def test_a_malformed_list_is_not_moved(plugin_file: Path) -> None:
    plugin_file.write_text(json.dumps({"describers": [{"source": LOCAL}]}))
    plugin_before = plugin_file.read_text()
    with pytest.raises(ValueError, match=re.escape(f"{plugin_file}: 'describers' is malformed")):   # names the file it read
        _script().migrate(dry_run=False)
    assert "describers" not in json.loads(settings.SETTINGS_FILE.read_text())
    assert plugin_file.read_text() == plugin_before and _backups(plugin_file) == []


def test_the_script_stops_when_the_core_settings_cannot_be_read(plugin_file: Path) -> None:
    settings.SETTINGS_FILE.write_text("{ not json")
    plugin_before = plugin_file.read_text()
    with pytest.raises(SystemExit, match="cannot be read"):
        _script().migrate(dry_run=False)
    assert (plugin_file.read_text(), settings.SETTINGS_FILE.read_text()) == (plugin_before, "{ not json")
    assert _backups(plugin_file) == []


def test_without_core_settings_the_script_starts_them_with_the_list(plugin_file: Path) -> None:
    settings.SETTINGS_FILE.unlink()
    assert _script().migrate(dry_run=False) == OLD_LIST
    assert json.loads(settings.SETTINGS_FILE.read_text()) == {"describers": OLD_LIST}
    assert json.loads(plugin_file.read_text()) == {"vision_mode": "on-demand"}
    assert _backups(plugin_file) == ["plugin_settings.json.bak-describers"]            # no core file to back up


def test_without_a_list_there_is_nothing_to_move(plugin_file: Path) -> None:
    plugin_file.write_text(json.dumps({"vision_mode": "on-demand"}))
    assert _script().migrate(dry_run=False) is None
    assert json.loads(settings.SETTINGS_FILE.read_text()) == {"ui_language": "de"}
