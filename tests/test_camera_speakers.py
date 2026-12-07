"""Speaking at a device a channel serves (``lib/camera_speakers.py`` over ``BaseChannel.speaker_room_for``): the core
asks every enabled channel and the one that answers speaks there — a channel that is off answers nothing, a silent
one None, and two at one address are loud. The channel that answers is taken from the registry; the Portal answers
from its door table (``doors.py``), the host compared without a scheme, a port, a path, credentials or case."""

import json

import pytest

from aifred.lib.camera_speakers import SpeakerAt, speaker_at


class _Channel:
    """A stand-in channel: it answers for every address with its room (None: it cannot speak there)."""

    def __init__(self, room: str | None) -> None:
        self._room = room

    def speaker_room_for(self, address: str) -> str | None:
        return self._room


def _enabled(monkeypatch: pytest.MonkeyPatch, channels: dict[str, _Channel]) -> None:
    from aifred.lib import plugin_registry

    monkeypatch.setattr(plugin_registry, "on_channels", lambda: channels)


def test_the_core_finds_the_channel_that_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    _enabled(monkeypatch, {"silent": _Channel(None), "loud": _Channel("Haustür")})
    assert speaker_at("192.168.1.50") == SpeakerAt(channel="loud", room="Haustür")


def test_an_off_channel_and_a_silent_one_answer_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    _enabled(monkeypatch, {})                       # the switch is off: not among the enabled channels
    assert speaker_at("192.168.1.50") is None
    _enabled(monkeypatch, {"quiet": _Channel(None)})    # on, but it cannot speak there
    assert speaker_at("192.168.1.50") is None


def test_two_channels_at_one_address_are_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    _enabled(monkeypatch, {"one": _Channel("A"), "two": _Channel("A")})
    with pytest.raises(RuntimeError, match="more than one channel speaks at '192.168.1.50'"):
        speaker_at("192.168.1.50")


# ── The Portal's answer: the door table's host, seen through scheme, port, path, credentials and case ──


def test_the_door_table_answers_with_the_door_as_the_room(monkeypatch, channels_on, portal_doors) -> None:
    portal_doors.write_text(json.dumps([{"name": "Haustür", "host": "192.168.1.50", "user": "u"}]))
    channels_on("portal")
    assert speaker_at("192.168.1.50") == SpeakerAt(channel="portal", room="Haustür")


def test_an_off_channel_serves_no_camera(monkeypatch, channels_on, portal_doors) -> None:
    portal_doors.write_text(json.dumps([{"name": "Haustür", "host": "192.168.1.50", "user": "u"}]))
    channels_on()                                   # no channel on: the door offers nothing
    assert speaker_at("192.168.1.50") is None


def test_the_host_comparison_sees_through_scheme_port_path_credentials_and_case(
    monkeypatch, channels_on, portal_doors,
) -> None:
    portal_doors.write_text(json.dumps([{"name": "Haustür", "host": "192.168.1.50", "user": "u"}]))
    channels_on("portal")
    for address in (
        "192.168.1.50:554",        # with its port
        "RTSP://192.168.1.50:554",  # with its scheme
        "rtsp://user:secret@192.168.1.50:554/Preview_01_sub",   # credentials and a path
        " 192.168.1.50 ",           # whitespace
        "192.168.1.50",             # as it is
    ):
        assert speaker_at(address) == SpeakerAt(channel="portal", room="Haustür"), address


def test_the_host_comparison_ignores_the_case_of_the_host(monkeypatch, channels_on, portal_doors) -> None:
    portal_doors.write_text(json.dumps([{"name": "Haustür", "host": "CamEra.Local", "user": "u"}]))
    channels_on("portal")
    assert speaker_at("camera.LOCAL:554") == SpeakerAt(channel="portal", room="Haustür")


def test_a_host_of_another_camera_is_nobody(monkeypatch, channels_on, portal_doors) -> None:
    portal_doors.write_text(json.dumps([{"name": "Haustür", "host": "192.168.1.50", "user": "u"}]))
    channels_on("portal")
    assert speaker_at("192.168.1.51") is None
    assert speaker_at("") is None


def test_the_port_of_a_bracketed_ipv6_is_inside_the_brackets(monkeypatch, channels_on, portal_doors) -> None:
    portal_doors.write_text(json.dumps([{"name": "Haustür", "host": "fe80::1", "user": "u"}]))
    channels_on("portal")
    for address in ("fe80::1", "[fe80::1]:554", "rtsp://[fe80::1]:554/"):
        assert speaker_at(address) == SpeakerAt(channel="portal", room="Haustür"), address
