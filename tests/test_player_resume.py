"""Going on with a saved track (``playback.resume_saved``, one place for the tool ``audio_resume`` and the core's media
library a channel asks): the pre-roll only where it makes sense (a stream only when the settings ask for it, never for
a track shorter than the minimum), an item named explicitly, nothing unfinished as a case of its own, an unknown or
unreadable source as an error (the puck's resume caught OSError too). The library hands the result on as the core's
``ResumeResult``; the puck logs "nothing unfinished" as info, a failure as a warning."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from aifred.lib.media_library import ResumeResult
from aifred.lib.plugin_base import PluginContext
from aifred.plugins.tools.audio_player import audio_state as audio_state_module
from aifred.plugins.tools.audio_player import config as player_config
from aifred.plugins.tools.audio_player import playback, player_settings
from aifred.plugins.tools.audio_player.audio_state import AudioState
from aifred.plugins.tools.audio_player.library import PLAYER_LIBRARY

CTX = PluginContext(agent_id="aifred", lang="de", session_id="s1", source="browser")


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """A long audio book, a short jingle and a radio stream, each with a saved position; the start position a sink is
    asked for is recorded (the sink answers it started there)."""
    root = tmp_path / "media" / "audio"
    (root / "Hörbuch").mkdir(parents=True)
    for name in ("kapitel.mp3", "jingle.mp3"):
        (root / "Hörbuch" / name).write_bytes(b"\0")
    monkeypatch.setattr(player_config, "MEDIA_AUDIO_DIR", root)
    settings = tmp_path / "settings.json"
    monkeypatch.setattr(player_settings, "SETTINGS_PATH", settings)
    state = AudioState(tmp_path / "audio_state.json")
    monkeypatch.setattr(audio_state_module, "audio_state", state)
    started: list[float | None] = []

    async def route_play(ctx: PluginContext, src: Any, target: str | None, start: float | None) -> dict[str, Any]:
        started.append(start)
        return {"success": True, "target": target or "local", "state_key": src.state_key, "resumed_at_sec": start or 0.0}

    monkeypatch.setattr(playback, "route_play", route_play)
    return {"settings": settings, "state": state, "started": started}


def _settings(world: dict[str, Any], **resume: Any) -> None:
    world["settings"].write_text(json.dumps({
        "sources": {"Radio": {"type": "http_stream", "url": "http://radio/x"}}, "resume": resume,
    }), encoding="utf-8")


def _resume(item: str | None = None, pre_roll: float = 7.0) -> dict[str, Any]:
    return asyncio.run(playback.resume_saved(CTX, item, None, pre_roll))


def test_an_audio_book_goes_on_a_little_earlier(world: dict[str, Any]) -> None:
    _settings(world)
    world["state"].update(key="Hörbuch/kapitel.mp3", uri="/x", pos_sec=100.0, duration_sec=3600.0)
    done = _resume()
    assert world["started"] == [93.0]
    assert (done["state_key"], done["started_pos_sec"], done["pre_roll_applied_sec"]) == ("Hörbuch/kapitel.mp3", 93.0, 7.0)


def test_a_track_shorter_than_the_minimum_goes_on_where_it_stopped(world: dict[str, Any]) -> None:
    _settings(world)
    world["state"].update(key="Hörbuch/jingle.mp3", uri="/x", pos_sec=20.0, duration_sec=45.0)
    _resume()
    assert world["started"] == [20.0]


@pytest.mark.parametrize(("for_streams", "start"), [(False, 50.0), (True, 43.0)])
def test_a_stream_gets_the_pre_roll_only_when_the_settings_ask_for_it(world: dict[str, Any], for_streams: bool, start: float) -> None:
    _settings(world, pre_roll_for_streams=for_streams)
    world["state"].update(key="Radio", uri="http://radio/x", pos_sec=50.0, duration_sec=None)
    _resume()
    assert world["started"] == [start]


def test_an_item_named_explicitly_goes_before_the_last_played(world: dict[str, Any]) -> None:
    _settings(world)
    world["state"].update(key="Hörbuch/kapitel.mp3", uri="/x", pos_sec=300.0, duration_sec=3600.0)
    world["state"].update(key="Hörbuch/jingle.mp3", uri="/x", pos_sec=10.0, duration_sec=45.0)     # played last
    assert _resume("Hörbuch/kapitel.mp3")["state_key"] == "Hörbuch/kapitel.mp3"
    assert world["started"] == [293.0]


def test_nothing_unfinished_is_a_case_of_its_own(world: dict[str, Any]) -> None:
    _settings(world)
    done = _resume()
    assert done["success"] is False and done["nothing_unfinished"] is True
    assert world["started"] == []
    assert asyncio.run(PLAYER_LIBRARY.resume_last("local", CTX, 3.0)) == ResumeResult(
        False, nothing_unfinished=True, error="no paused playback and no unfinished audio in state")


def test_an_unknown_source_is_an_error_not_nothing_unfinished(world: dict[str, Any]) -> None:
    _settings(world)
    world["state"].update(key="Weg/datei.mp3", uri="/x", pos_sec=10.0, duration_sec=600.0)
    done = asyncio.run(PLAYER_LIBRARY.resume_last("local", CTX, 3.0))
    assert done.success is False and done.nothing_unfinished is False and "cannot resolve 'Weg/datei.mp3'" in done.error
    assert world["started"] == []


def test_unreadable_settings_are_an_error_of_the_result_as_before(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    world["state"].update(key="Hörbuch/kapitel.mp3", uri="/x", pos_sec=100.0, duration_sec=3600.0)

    def unreadable() -> dict[str, Any]:
        raise PermissionError("settings.json")

    monkeypatch.setattr(player_settings, "load_player_settings", unreadable)
    done = _resume()
    assert done["success"] is False and "cannot resolve" in done["error"]


def test_the_library_hands_on_a_successful_resume(world: dict[str, Any]) -> None:
    _settings(world)
    world["state"].update(key="Hörbuch/kapitel.mp3", uri="/x", pos_sec=100.0, duration_sec=3600.0)
    assert asyncio.run(PLAYER_LIBRARY.resume_last("freeecho2:buero", CTX, 3.0)) == ResumeResult(
        True, state_key="Hörbuch/kapitel.mp3", started_pos_sec=97.0, pre_roll_applied_sec=3.0)
