"""The describer list is core (the chat's image describer): it lives in settings.json and never in the settings of
the camera plugin, so it is read and written whether that plugin is on, off or missing (5c-1, 01.12.2026)."""

from __future__ import annotations

import json
from pathlib import Path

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

