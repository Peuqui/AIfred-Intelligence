"""Tests for sink-target resolution (groups / broadcast / single room).

resolve_announce_targets expands a sink target into concrete recipients: a channel that speaks in rooms names its
rooms itself (``BaseChannel.announce_rooms``; the FreeEcho.2 plugin: "*" for all connected rooms, "@group" for
configured rooms); every other channel resolves to a single recipient. Broadcast/group knowledge stays server-side
so the firmware stays room-only. ``deliver_text`` delivers on that routing: a room channel into its rooms, any
other channel to its recipient."""

from __future__ import annotations

import asyncio

import pytest

import aifred.lib.message_processor as mp
from aifred.lib import plugin_registry
from aifred.lib.tts_voices import Sender
from aifred.plugins.channels.freeecho2_channel import FreeEchoChannel_instance
from aifred.plugins.channels.freeecho2_channel import _shared as shared


def _set_devices(monkeypatch: pytest.MonkeyPatch, rooms: list[str]) -> None:
    monkeypatch.setattr(shared, "_devices", {r: object() for r in rooms})


class _RoomChannel:
    """A channel that speaks in rooms, as the core sees it: the flag and the rooms it names."""

    speaks_in_rooms = True

    def __init__(self) -> None:
        self.asked: list[str] = []

    def announce_rooms(self, target: str) -> list[str]:
        self.asked.append(target)
        return ["halle"] if target == "@unten" else []


class TestCoreAsksTheChannel:
    def test_a_room_channel_names_its_rooms_itself(self, monkeypatch: pytest.MonkeyPatch) -> None:
        channel = _RoomChannel()
        monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channel if name == "rooms" else None)
        assert mp.announces_in_rooms("rooms") is True
        assert mp.resolve_announce_targets("rooms", "@unten") == ["halle"]
        assert channel.asked == ["@unten"]

    def test_a_missing_channel_does_not_speak_in_rooms(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(plugin_registry, "get_channel", lambda name: None)
        assert mp.announces_in_rooms("rooms") is False

    def test_the_echo_channel_reports_that_it_speaks_in_rooms(self) -> None:
        assert mp.announces_in_rooms("freeecho2") is True
        assert mp.announces_in_rooms("telegram") is False


class TestFreeEcho2Targets:
    def test_broadcast_all_connected_rooms(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_devices(monkeypatch, ["wohnzimmer", "kueche"])
        out = FreeEchoChannel_instance.announce_rooms("*")
        assert set(out) == {"wohnzimmer", "kueche"}

    def test_broadcast_empty_when_none_connected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_devices(monkeypatch, [])
        assert FreeEchoChannel_instance.announce_rooms("*") == []

    def test_group_resolves_to_connected_rooms(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_devices(monkeypatch, ["wohnzimmer", "kueche"])
        monkeypatch.setattr(shared, "room_groups", lambda: {"erdgeschoss": ["wohnzimmer", "kueche"]})
        out = FreeEchoChannel_instance.announce_rooms("@erdgeschoss")
        assert out == ["wohnzimmer", "kueche"]

    def test_group_filters_out_disconnected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Group lists kueche but only wohnzimmer is connected → only wohnzimmer.
        _set_devices(monkeypatch, ["wohnzimmer"])
        monkeypatch.setattr(shared, "room_groups", lambda: {"erdgeschoss": ["wohnzimmer", "kueche"]})
        assert FreeEchoChannel_instance.announce_rooms("@erdgeschoss") == ["wohnzimmer"]

    def test_unknown_group_is_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_devices(monkeypatch, ["wohnzimmer"])
        monkeypatch.setattr(shared, "room_groups", dict)
        assert FreeEchoChannel_instance.announce_rooms("@nope") == []

    def test_connected_room_returned(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_devices(monkeypatch, ["Puck-2"])
        assert FreeEchoChannel_instance.announce_rooms("Puck-2") == ["Puck-2"]

    def test_unknown_room_is_empty_not_false_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The LLM hallucinated "wohnzimmer"; only Puck-2 is connected → [].
        _set_devices(monkeypatch, ["Puck-2"])
        assert FreeEchoChannel_instance.announce_rooms("wohnzimmer") == []

    def test_strips_channel_prefix(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # LLM passed "freeecho2:Puck-2" → prefix stripped, room is connected.
        _set_devices(monkeypatch, ["Puck-2"])
        assert FreeEchoChannel_instance.announce_rooms("freeecho2:Puck-2") == ["Puck-2"]

    def test_empty_target_is_broadcast(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_devices(monkeypatch, ["Puck-2", "kueche"])
        assert set(FreeEchoChannel_instance.announce_rooms("")) == {"Puck-2", "kueche"}

    def test_the_core_reaches_the_plugins_rooms(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_devices(monkeypatch, ["Puck-2"])
        assert mp.resolve_announce_targets("freeecho2", "*") == ["Puck-2"]


class TestOtherChannelTargets:
    def test_single_resolved_recipient(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mp, "_resolve_channel_recipient",
                            lambda ch, r: "chat-42")
        assert mp.resolve_announce_targets("telegram", "") == ["chat-42"]

    def test_empty_when_unresolvable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mp, "_resolve_channel_recipient", lambda ch, r: "")
        assert mp.resolve_announce_targets("telegram", "") == []


class TestDeliverText:
    """``deliver_text``: a finished text goes to the channel and target — a room channel into the rooms its target
    resolves to (``announce_into_rooms``, each room's bubble), any other channel to its recipient
    (``announce_to_channel``, with the session and bubble it belongs to)."""

    def test_a_room_channel_goes_to_the_rooms(self, monkeypatch: pytest.MonkeyPatch) -> None:
        channel = _RoomChannel()
        monkeypatch.setattr(plugin_registry, "get_channel", lambda name: channel if name == "rooms" else None)
        into: list[tuple] = []

        async def into_rooms(ch, rooms, text, sender, metadata):
            into.append((ch, rooms, text, sender, metadata))
            return list(rooms)

        async def to_channel(*args, **kwargs):
            raise AssertionError("a room channel is not sent to a recipient")

        monkeypatch.setattr(mp, "announce_into_rooms", into_rooms)
        monkeypatch.setattr(mp, "announce_to_channel", to_channel)
        sender = Sender("Codine", None)
        ok = asyncio.run(mp.deliver_text("rooms", "@unten", "Guten Morgen",
                                         sender=sender, metadata={"audio_type": "notification"}))
        assert ok is True
        assert into == [("rooms", ["halle"], "Guten Morgen", sender, {"audio_type": "notification"})]

    def test_another_channel_goes_to_its_recipient(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(plugin_registry, "get_channel", lambda name: None)
        sent: list[tuple] = []

        async def into_rooms(*args, **kwargs):
            raise AssertionError("a channel without rooms is not announced in rooms")

        async def to_channel(channel, recipient, text, *, sender, session_id, bubble, metadata):
            sent.append((channel, recipient, text, sender, session_id, bubble, metadata))
            return True

        monkeypatch.setattr(mp, "announce_into_rooms", into_rooms)
        monkeypatch.setattr(mp, "announce_to_channel", to_channel)
        sender = Sender("Codine", None)
        ok = asyncio.run(mp.deliver_text("telegram", "chat-42", "Bericht",
                                         sender=sender, session_id="sitzung", metadata={"subject": "Bericht"}))
        assert ok is True
        assert sent == [("telegram", "chat-42", "Bericht", sender, "sitzung", None, {"subject": "Bericht"})]


class TestGroupsLoader:
    def test_missing_file_no_groups(self, monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
        import aifred.lib.config as cfg
        monkeypatch.setattr(cfg, "DATA_DIR", tmp_path)
        assert shared.room_groups() == {}

    def test_parses_groups_and_skips_non_lists(self, monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
        import aifred.lib.config as cfg
        monkeypatch.setattr(cfg, "DATA_DIR", tmp_path)
        (tmp_path / "freeecho2_groups.json").write_text(
            '{"eg": ["wohnzimmer", "kueche"], "bad": "not-a-list"}',
            encoding="utf-8",
        )
        groups = shared.room_groups()
        assert groups == {"eg": ["wohnzimmer", "kueche"]}
