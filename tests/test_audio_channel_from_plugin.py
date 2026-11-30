"""A channel plugin with speakers of its own brings its audio sink itself (``BaseChannel.audio_output``); the core
offers it only while the channel's main switch is on. Off, its targets are gone: nothing resolves them, nothing
lists them, switching the player off does not reach them (Aus heißt aus). The core keeps no registration to undo."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest

from aifred.lib import audio_channels, plugin_registry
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
    assert audio_channels.resolve(TARGET) is audio_channel.AUDIO_CHANNEL
    assert audio_channel.AUDIO_CHANNEL in audio_channels.all_channels()
    assert TARGET in [target.id for target in audio_channels.all_targets(CTX)]


def test_off_the_pucks_are_no_targets(channels_on: Any, puck_connected: None) -> None:
    channels_on()
    assert audio_channels.resolve(TARGET) is None
    assert audio_channel.AUDIO_CHANNEL not in audio_channels.all_channels()
    assert TARGET not in [target.id for target in audio_channels.all_targets(CTX)]
    assert audio_channels.resolve("local") is not None   # the core's own channels stay


def test_the_switch_counts_at_once(monkeypatch: pytest.MonkeyPatch, puck_connected: None) -> None:
    switched_on = {"freeecho2"}
    monkeypatch.setattr(plugin_registry, "channel_switch", lambda name, switch: switch == "monitor" and name in switched_on)
    assert audio_channels.resolve(TARGET) is audio_channel.AUDIO_CHANNEL
    switched_on.clear()
    assert audio_channels.resolve(TARGET) is None
    switched_on.add("freeecho2")
    assert audio_channels.resolve(TARGET) is audio_channel.AUDIO_CHANNEL


@pytest.mark.parametrize("on", [True, False])
def test_switching_the_player_off_reaches_the_pucks_only_while_the_channel_is_on(
    channels_on: Any, monkeypatch: pytest.MonkeyPatch, on: bool,
) -> None:
    channels_on(*(["freeecho2"] if on else []))
    stop_player = AsyncMock(return_value=True)
    monkeypatch.setattr(audio_channel.AUDIO_CHANNEL, "running_targets", lambda: [TARGET])
    monkeypatch.setattr(audio_channel.AUDIO_CHANNEL, "stop_player", stop_player)
    asyncio.run(audio_channels.stop_everything())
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
    assert audio_channels.resolve("shelf:kitchen") is channel.audio_output
    monkeypatch.setattr(plugin_registry, "on_channels", dict)
    assert audio_channels.resolve("shelf:kitchen") is None
