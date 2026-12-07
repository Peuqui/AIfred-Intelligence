"""Die Räume anderer Kanäle, in denen eine Aufnahme läuft (Kern-Schnittstelle ``BaseChannel.plays_recordings`` /
``play_recording``), und der Weg dorthin (``message_processor``). Stellvertreter-Kanäle statt echter Plugins: der Kern
kennt keinen Kanal beim Namen, der Test auch nicht."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

import aifred.lib.message_processor as mp
from aifred.lib import plugin_registry
from aifred.lib.plugin_base import BaseChannel, CredentialField
from aifred.lib.user_error import Conflict, Missing


class DoorChannel:
    """Ein Kanal, der in Räumen spricht und Aufnahmen abspielt. ``played``: (Raum, Datei, Label, woher die Aufnahme
    kam) je Aufruf."""

    speaks_in_rooms = True
    plays_recordings = True

    def __init__(self, rooms: list[str]) -> None:
        self.rooms = rooms
        self.played: list[tuple[str, str, str, tuple[str, str] | None]] = []
        self.error: Exception | None = None

    def announce_rooms(self, target: str) -> list[str]:
        return self.rooms if target in ("", "*") else [r for r in self.rooms if r == target]

    async def play_recording(
        self, room: str, wav_path: str, label: str, reply_to: tuple[str, str] | None = None,
    ) -> None:
        if self.error is not None:
            raise self.error
        self.played.append((room, wav_path, label, reply_to))


class SpeakingOnlyChannel(DoorChannel):
    """Spricht in Räumen, spielt aber keine Aufnahme ab."""

    plays_recordings = False


class MessageChannel:
    """Ein Kanal, der an Menschen sendet (keine Räume)."""

    speaks_in_rooms = False
    plays_recordings = False

    def announce_rooms(self, target: str) -> list[str]:
        raise AssertionError("a channel that does not speak in rooms is never asked for its rooms")


class BareChannel(BaseChannel):
    """Ein Kanal, der nur das Pflichtprogramm von ``BaseChannel`` hat: nichts überschrieben, was Aufnahmen betrifft."""

    name = "bare"
    icon = "x"
    emoji = "x"
    credential_fields: list[CredentialField] = []

    def is_configured(self) -> bool:
        return True

    def apply_credentials(self, values: dict[str, str]) -> None:
        pass

    async def listener_loop(self) -> None:
        pass

    async def send_reply(self, outbound: Any, original: Any) -> None:
        pass

    def build_context(self, message: Any) -> str:
        return ""


class Registry:
    """Die Kanäle im Register und ihre Hauptschalter (``switches``: alle an)."""

    def __init__(self) -> None:
        self.channels: dict[str, Any] = {
            "doors": DoorChannel(["Portal", "Garten"]),
            "mute": SpeakingOnlyChannel(["Flur"]),
            "pucks": DoorChannel(["Küche"]),
            "mail": MessageChannel(),
        }
        self.switches = {name: True for name in self.channels}


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> Registry:
    known = Registry()
    monkeypatch.setattr(plugin_registry, "all_channels", lambda: dict(known.channels))
    monkeypatch.setattr(plugin_registry, "get_channel", lambda name: known.channels.get(name))
    monkeypatch.setattr(plugin_registry, "plugin_label", lambda channel: "Haustüren")
    monkeypatch.setattr(plugin_registry, "channel_switch", lambda name, switch: known.switches.get(name, False))
    return known


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_the_base_channel_plays_no_recordings_unless_it_says_so() -> None:
    channel = BareChannel()
    assert channel.plays_recordings is False
    with pytest.raises(NotImplementedError, match="plays no recordings"):
        run(channel.play_recording("Portal", "a.wav", "test"))


def test_the_rooms_of_the_other_channels_that_play_recordings_are_listed_without_the_asking_channel(registry: Registry) -> None:
    assert mp.recording_rooms_of_other_channels("pucks") == [("doors", "Portal"), ("doors", "Garten")]
    assert mp.recording_rooms_of_other_channels("doors") == [("pucks", "Küche")]


def test_a_channel_that_is_off_has_no_rooms_to_offer(registry: Registry) -> None:
    registry.switches["doors"] = False
    assert mp.recording_rooms_of_other_channels("pucks") == []


def test_a_channel_that_only_speaks_or_sends_has_no_recording_rooms(registry: Registry) -> None:
    rooms = mp.recording_rooms_of_other_channels("none-of-them")
    assert {channel for channel, _ in rooms} == {"doors", "pucks"}      # not "mute", not "mail"


def test_a_recording_is_handed_to_the_channel_that_has_the_room(registry: Registry) -> None:
    run(mp.play_recording_in_room("doors", "Garten", "durchsage.wav", "Label"))
    assert registry.channels["doors"].played == [("Garten", "durchsage.wav", "Label", None)]


def test_the_core_tells_the_channel_where_a_recording_came_from(registry: Registry) -> None:
    run(mp.play_recording_in_room("doors", "Garten", "durchsage.wav", "Label", reply_to=("pucks", "Küche")))
    assert registry.channels["doors"].played == [("Garten", "durchsage.wav", "Label", ("pucks", "Küche"))]


def test_a_channel_that_is_off_plays_nothing(registry: Registry) -> None:
    registry.switches["doors"] = False
    with pytest.raises(Conflict):
        run(mp.play_recording_in_room("doors", "Portal", "a.wav", "Label"))
    assert registry.channels["doors"].played == []


@pytest.mark.parametrize(("channel", "room"), [
    ("doors", "Keller"),       # a room it does not have (any more)
    ("mute", "Flur"),          # a channel that plays no recordings
    ("mail", "Flur"),          # a channel without rooms
])
def test_a_room_without_recording_is_an_error_naming_it(registry: Registry, channel: str, room: str) -> None:
    with pytest.raises(Missing) as refused:
        run(mp.play_recording_in_room(channel, room, "a.wav", "Label"))
    assert refused.value.key == "no_recording_room" and room in refused.value.message("de")
    assert registry.channels["doors"].played == [] and registry.channels["mute"].played == []


def test_a_channel_that_cannot_play_raises_its_reason(registry: Registry) -> None:
    registry.channels["doors"].error = ConnectionRefusedError("camera.test:554")
    with pytest.raises(ConnectionRefusedError, match="camera.test"):
        run(mp.play_recording_in_room("doors", "Portal", "a.wav", "Label"))
