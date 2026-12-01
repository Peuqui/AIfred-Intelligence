"""The puck reaches the player only through the core (``lib/media_library.py``): the player reports its library as
``media_library``, the channel asks the core. Off or missing, the channel gets nothing: "go on" at the puck plays
nothing (before 5b it played the last track although the player was switched off), its positions go nowhere. On,
everything works as before: the last unfinished track goes on in the room, a little before where it stopped."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from aifred.lib import plugin_registry
from aifred.lib.media_library import media_library
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel_instance, audio_channel
from aifred.plugins.tools import audio_player
from aifred.plugins.tools.audio_player import audio_state as audio_state_module
from aifred.plugins.tools.audio_player import config as player_config
from aifred.plugins.tools.audio_player.audio_state import AudioState

ROOM = "buero"
TARGET = f"freeecho2:{ROOM}"
KEY = "Hörbuch/kapitel.mp3"


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AudioState:
    """The player's positions in a file of the test, with one unfinished audio book at 100 s of 3600 s."""
    fresh = AudioState(tmp_path / "audio_state.json")
    fresh.update(key=KEY, uri="/x/kapitel.mp3", pos_sec=100.0, duration_sec=3600.0)
    monkeypatch.setattr(audio_state_module, "audio_state", fresh)
    return fresh


@pytest.fixture
def library_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The source the saved track lives in: a folder under the player's media root."""
    root = tmp_path / "media" / "audio"
    (root / "Hörbuch").mkdir(parents=True)
    (root / "Hörbuch" / "kapitel.mp3").write_bytes(b"\0")
    monkeypatch.setattr(player_config, "MEDIA_AUDIO_DIR", root)


@pytest.fixture
def player(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Switch the player on (True) or off (False) for the core's question."""
    def switch(on: bool) -> None:
        monkeypatch.setattr(plugin_registry, "discover_tools", lambda: [audio_player.plugin] if on else [])

    return switch


@pytest.fixture
def puck(monkeypatch: pytest.MonkeyPatch, channels_on: Any) -> AsyncMock:
    """The channel on, a puck in the room; what its sink is asked to play is recorded."""
    channels_on("freeecho2")
    monkeypatch.setattr(audio_channel, "_connected_devices", lambda: {ROOM: object()})
    play = AsyncMock(return_value={"success": True, "target": TARGET})
    monkeypatch.setattr(audio_channel.AUDIO_CHANNEL, "play", play)
    return play


def test_the_core_offers_the_library_only_while_the_player_is_on(player: Any) -> None:
    player(False)
    assert media_library() is None
    player(True)
    assert media_library() is audio_player.plugin.media_library


def test_go_on_at_the_puck_plays_nothing_while_the_player_is_off(player: Any, state: AudioState, puck: AsyncMock) -> None:
    player(False)
    asyncio.run(FreeEchoChannel_instance._handle_command_token("_resume", ROOM))
    puck.assert_not_awaited()


def test_go_on_at_the_puck_resumes_the_last_track_while_the_player_is_on(
    player: Any, state: AudioState, library_folder: None, puck: AsyncMock,
) -> None:
    player(True)
    asyncio.run(FreeEchoChannel_instance._handle_command_token("_resume", ROOM))
    puck.assert_awaited_once()
    assert puck.await_args is not None
    source, target, start_sec, _ctx = puck.await_args.args
    assert (source.state_key, target) == (KEY, TARGET)
    assert start_sec == pytest.approx(97.0)      # the puck's own pre-roll: a wake word, no cold start


def test_the_heard_position_reaches_the_player_only_while_it_is_on(player: Any, state: AudioState) -> None:
    player(False)
    FreeEchoChannel_instance._override_position_with_consumed_ms(ROOM, 5000, stream_offset_sec=200.0)
    assert (state.get(KEY) or {})["pos_sec"] == 100.0
    player(True)
    FreeEchoChannel_instance._override_position_with_consumed_ms(ROOM, 5000, stream_offset_sec=200.0)
    entry = state.get(KEY) or {}
    assert (entry["pos_sec"], entry["duration_sec"], entry["uri"]) == (205.0, 3600.0, "/x/kapitel.mp3")


def test_the_puck_stream_s_reports_reach_the_player_only_while_it_is_on(player: Any, state: AudioState) -> None:
    from aifred.plugins.channels.freeecho2_channel import audio_stream

    player(False)
    audio_stream._report_progress("Musik/a.mp3", "/m/a.mp3", 12.5, 180.0)
    assert state.get("Musik/a.mp3") is None
    player(True)
    audio_stream._report_progress("Musik/a.mp3", "/m/a.mp3", 12.5, 180.0)
    assert (state.get("Musik/a.mp3") or {})["pos_sec"] == 12.5
    audio_player.plugin.media_library.track_completed("Musik/a.mp3")
    assert (state.get("Musik/a.mp3") or {})["completed"] is True


def test_nothing_unfinished_at_the_puck_is_info_not_a_warning(
    player: Any, puck: AsyncMock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setattr(audio_state_module, "audio_state", AudioState(tmp_path / "empty.json"))
    logged: list[tuple[str, str]] = []
    monkeypatch.setattr(FreeEchoChannel_instance, "channel_log", lambda message, level="info": logged.append((message, level)))
    player(True)
    asyncio.run(FreeEchoChannel_instance._smart_resume_on_freeecho2(ROOM))
    puck.assert_not_awaited()
    assert logged == [(f"💤 [FreeEcho.2 {ROOM}] _resume: no unfinished audio in state", "info")]
