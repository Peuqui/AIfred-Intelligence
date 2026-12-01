"""A channel plugin with speakers of its own brings its audio sink itself (``BaseChannel.audio_output``); the core
offers it only while the channel's main switch is on (``audio_channels.channel_sinks``), and the player plays on it
through that. Off, its targets are gone: nothing resolves them, nothing lists them, switching the player off does not
reach them (Aus heißt aus). The core keeps no registration to undo."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from aifred.lib import audio_channels, plugin_registry
from aifred.plugins.tools.audio_player import sinks
from aifred.lib.plugin_base import PluginContext
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel_instance, audio_channel

ROOM = "buero"
TARGET = f"freeecho2:{ROOM}"
CTX = PluginContext(agent_id="aifred", lang="de", session_id="", source="freeecho2", metadata={"room": ROOM})


@pytest.fixture
def puck_connected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audio_channel, "_connected_devices", lambda: {ROOM: object()})


def test_the_echo_channel_reports_its_sink() -> None:
    assert FreeEchoChannel_instance.audio_output is audio_channel.AUDIO_CHANNEL


def test_on_the_pucks_are_targets(channels_on: Any, puck_connected: None) -> None:
    channels_on("freeecho2")
    assert sinks.resolve(TARGET) is audio_channel.AUDIO_CHANNEL
    assert audio_channel.AUDIO_CHANNEL in sinks.all_channels()
    assert TARGET in [target.id for target in sinks.all_targets(CTX)]


def test_off_the_pucks_are_no_targets(channels_on: Any, puck_connected: None) -> None:
    channels_on()
    assert sinks.resolve(TARGET) is None
    assert audio_channel.AUDIO_CHANNEL not in sinks.all_channels()
    assert TARGET not in [target.id for target in sinks.all_targets(CTX)]
    assert sinks.resolve("local") is not None   # the player's own sinks stay


def test_the_switch_counts_at_once(monkeypatch: pytest.MonkeyPatch, puck_connected: None) -> None:
    switched_on = {"freeecho2"}
    monkeypatch.setattr(plugin_registry, "channel_switch", lambda name, switch: switch == "monitor" and name in switched_on)
    assert sinks.resolve(TARGET) is audio_channel.AUDIO_CHANNEL
    switched_on.clear()
    assert sinks.resolve(TARGET) is None
    switched_on.add("freeecho2")
    assert sinks.resolve(TARGET) is audio_channel.AUDIO_CHANNEL


@pytest.mark.parametrize("on", [True, False])
def test_switching_the_player_off_reaches_the_pucks_only_while_the_channel_is_on(
    channels_on: Any, monkeypatch: pytest.MonkeyPatch, on: bool,
) -> None:
    channels_on(*(["freeecho2"] if on else []))
    stop_player = AsyncMock(return_value=True)
    monkeypatch.setattr(audio_channel.AUDIO_CHANNEL, "running_targets", lambda: [TARGET])
    monkeypatch.setattr(audio_channel.AUDIO_CHANNEL, "stop_player", stop_player)
    asyncio.run(sinks.stop_everything())
    assert stop_player.await_args_list == ([((TARGET,),)] if on else [])


class _Sink:
    """Any plugin's sink: the core asks nothing but the protocol."""

    name = "shelf"

    def can_handle(self, target_id: str) -> bool:
        return target_id.startswith("shelf:")


class _ShelfChannel:
    audio_output = _Sink()


def test_the_core_takes_any_channel_s_sink(monkeypatch: pytest.MonkeyPatch) -> None:
    channel = _ShelfChannel()
    monkeypatch.setattr(plugin_registry, "on_channels", lambda: {"shelf": channel})
    assert audio_channels.channel_sinks() == [channel.audio_output]
    assert sinks.resolve("shelf:kitchen") is channel.audio_output
    monkeypatch.setattr(plugin_registry, "on_channels", dict)
    assert audio_channels.channel_sinks() == []
    assert sinks.resolve("shelf:kitchen") is None


class _PlayingStream:
    """A stream the player started on the puck: what the puck's frames have to reach."""

    stream_start_offset_sec = 42.5

    def __init__(self) -> None:
        self.flow: list[str] = []

    def notify_flow(self, state: str) -> None:
        self.flow.append(state)


@pytest.fixture
def playing_on_the_puck(channels_on: Any, monkeypatch: pytest.MonkeyPatch) -> _PlayingStream:
    """The channel is on and its sink (as the player resolves it) has a stream running in the room."""
    channels_on("freeecho2")
    assert sinks.resolve(TARGET) is audio_channel.AUDIO_CHANNEL
    stream = _PlayingStream()
    monkeypatch.setitem(audio_channel.AUDIO_CHANNEL._streams, ROOM, stream)
    return stream


def _frame(channel: Any, frame: dict[str, Any]) -> None:
    ws = AsyncMock()
    asyncio.run(channel._handle_text(ws, frame, ROOM))


@pytest.mark.parametrize("state", ["pause", "resume"])
def test_the_puck_s_flow_frame_reaches_the_player_s_stream(playing_on_the_puck: _PlayingStream, state: str) -> None:
    _frame(FreeEchoChannel_instance, {"type": "flow", "state": state})
    assert playing_on_the_puck.flow == [state]


def test_a_wake_turns_the_puck_s_position_into_the_track_s_by_the_stream_s_start_offset(
    playing_on_the_puck: _PlayingStream, monkeypatch: pytest.MonkeyPatch,
) -> None:
    override = MagicMock()
    monkeypatch.setattr(FreeEchoChannel_instance, "_override_position_with_consumed_ms", override)
    monkeypatch.setattr(FreeEchoChannel_instance, "_handle_command_token", AsyncMock())
    _frame(FreeEchoChannel_instance, {"type": "wake", "room": ROOM, "agent": "_stop", "consumed_ms": 1000})
    override.assert_called_once_with(ROOM, 1000, stream_offset_sec=_PlayingStream.stream_start_offset_sec)
