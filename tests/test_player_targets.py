"""Where the player plays when nobody names a target, and who may steer it: the sink a request came from says so itself
(``AudioOutputChannel.target_for``), the player knows no channel by name. A browser tab claims its session, a channel's
sink its room while the channel is on; no sink claims a chat channel's or a job's request: that plays on the server's
speakers (the normal case, no warning) and gets only the read tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aifred.lib.plugin_base import PluginContext
from aifred.plugins.channels.freeecho2_channel import audio_channel
from aifred.plugins.tools import audio_player
from aifred.plugins.tools.audio_player import player_settings
from aifred.plugins.tools.audio_player.playback import resolve_target

CONTROL = {"audio_play", "audio_play_folder", "audio_pause", "audio_resume", "audio_stop", "audio_seek", "audio_skip",
           "audio_speed", "audio_index_rebuild"}


@pytest.fixture(autouse=True)
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The player's settings file of the test (absent: targets.default is "auto")."""
    path = tmp_path / "settings.json"
    monkeypatch.setattr(player_settings, "SETTINGS_PATH", path)
    return path


def _ctx(source: str, **metadata: Any) -> PluginContext:
    return PluginContext(agent_id="aifred", lang="de", session_id="s1", source=source, metadata=metadata)


def _tools(ctx: PluginContext) -> set[str]:
    return {tool.name for tool in audio_player.plugin.get_tools(ctx)}


def test_a_browser_tab_plays_in_its_session(channels_on: Any) -> None:
    channels_on()
    assert resolve_target(_ctx("browser"), None) == "browser:s1"
    assert CONTROL <= _tools(_ctx("browser"))


def test_a_channel_s_sink_claims_its_room_while_the_channel_is_on(channels_on: Any) -> None:
    channels_on("freeecho2")
    assert resolve_target(_ctx("freeecho2", room="buero"), None) == "freeecho2:buero"
    assert CONTROL <= _tools(_ctx("freeecho2", room="buero"))
    channels_on()
    assert resolve_target(_ctx("freeecho2", room="buero"), None) == "local"
    assert not CONTROL & _tools(_ctx("freeecho2", room="buero"))


@pytest.mark.parametrize("source", ["email", "telegram", "scheduler", "webhook"])
def test_a_request_no_sink_claims_plays_locally_without_a_warning_and_steers_nothing(
    channels_on: Any, source: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    channels_on("freeecho2", "email", "telegram")
    warned: list[str] = []
    monkeypatch.setattr(audio_channel, "log_message", lambda message, *args: warned.append(message))
    assert resolve_target(_ctx(source), None) == "local"
    assert warned == []
    assert not CONTROL & _tools(_ctx(source))
    assert {"audio_status", "audio_list", "audio_search"} <= _tools(_ctx(source))


def test_a_named_target_and_the_settings_default_come_first(channels_on: Any, settings: Path) -> None:
    channels_on("freeecho2")
    assert resolve_target(_ctx("freeecho2", room="buero"), "local") == "local"
    settings.write_text(json.dumps({"targets": {"default": "browser:s9"}}), encoding="utf-8")
    assert resolve_target(_ctx("freeecho2", room="buero"), None) == "browser:s9"


def test_a_puck_request_without_a_room_is_no_room_target_and_says_so(channels_on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    channels_on("freeecho2")
    warned: list[str] = []
    monkeypatch.setattr(audio_channel, "log_message", lambda message, *args: warned.append(message))
    assert audio_channel.AUDIO_CHANNEL.target_for(_ctx("freeecho2")) is None
    assert len(warned) == 1 and "room" in warned[0]
