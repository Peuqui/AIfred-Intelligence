"""Portal channel: its one room, the settings of the camera and ``send_reply`` (text -> TTS service -> 8 kHz samples ->
one backchannel session per announcement) with the fake TTS service and without a camera."""

import asyncio
import math
import struct
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

import pytest
from fake_tts_service import (
    FakeTTSService,
    audio_frame,
    catalog_row,
    error_frame,
    install_fake_service,
    summary_frame,
)

from aifred.lib import message_processor, plugin_registry, speech_synthesis
from aifred.lib.envelope import InboundMessage, OutboundMessage, ReplyPart
from aifred.lib.tts_voices import Sender
from aifred.plugins.channels import portal_channel
from aifred.plugins.channels.portal_channel import PortalChannel, backchannel, config

SETTINGS = {
    "PORTAL_CAMERA_HOST": "camera.test", "PORTAL_CAMERA_USER": "user", "PORTAL_CAMERA_PASSWORD": "secret",
}
ONE_SECOND_OF_SPEECH = struct.pack("<48000h", *(int(8000 * math.sin(2 * math.pi * 440 * n / 48000)) for n in range(48000)))


def run(coro):
    return asyncio.run(coro)


async def fake_convert(path: str, label: str) -> bytes:
    return Path(path).read_bytes()


class Door:
    """What the camera got: every announcement as (camera, samples); ``error`` makes the next one fail. ``tts`` is the
    service behind the channel."""

    def __init__(self, tts: FakeTTSService) -> None:
        self.tts = tts
        self.said: list[tuple[backchannel.Camera, list[int]]] = []
        self.error: Exception | None = None

    def speak(self, camera: backchannel.Camera, samples: Sequence[int]) -> backchannel.Spoken:
        if self.error is not None:
            raise self.error
        self.said.append((camera, list(samples)))
        return backchannel.Spoken(open_s=0.14, started=0.0, sent_s=len(samples) / backchannel.SEND_RATE)


@pytest.fixture
def door(monkeypatch, tmp_path):
    """The camera set up in the environment, the fake TTS service behind the channel, the camera's speaker as ``Door``."""
    for key, value in SETTINGS.items():
        monkeypatch.setenv(key, value)
    for key in ("PORTAL_CAMERA_PORT", "PORTAL_SPEAKER_STREAM", "PORTAL_MIC_STREAM", "PORTAL_LANGUAGE", "PORTAL_ROOM"):
        monkeypatch.delenv(key, raising=False)
    fake = FakeTTSService([catalog_row("xtts")])
    install_fake_service(monkeypatch, tmp_path, fake)
    monkeypatch.setattr(speech_synthesis, "convert_to_pcm", fake_convert)
    fake.script = [audio_frame(ONE_SECOND_OF_SPEECH) + summary_frame()]
    recorder = Door(fake)
    monkeypatch.setattr(portal_channel, "speak", recorder.speak)
    return recorder


def reply(text: str = "Hallo an der Tür.", agent: str = "aifred", **metadata) -> OutboundMessage:
    """What announce_to_channel hands the channel: the text and who says it."""
    return OutboundMessage(
        channel="portal", channel_id=config.DEFAULT_ROOM, recipient=config.DEFAULT_ROOM, text=text, metadata=metadata,
        parts=[ReplyPart(agent, text)],
    )


def system_turn() -> InboundMessage:
    return InboundMessage(channel="portal", channel_id=config.DEFAULT_ROOM, sender="system", text="", timestamp=datetime.now())


# ---- the room ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["", "*", "Portal", " Portal "])
def test_an_announcement_to_all_or_to_the_door_is_spoken_at_the_door(target):
    assert PortalChannel().announce_rooms(target) == ["Portal"]


@pytest.mark.parametrize("target", ["@haus", "Küche", "portal", "Tür"])
def test_any_other_room_is_not_reached(target):
    assert PortalChannel().announce_rooms(target) == []


def test_the_door_has_the_name_the_form_gives_it(monkeypatch):
    monkeypatch.setenv("PORTAL_ROOM", "Haustür")
    assert PortalChannel().announce_rooms("Haustür") == ["Haustür"]
    assert PortalChannel().announce_rooms("*") == ["Haustür"]
    assert PortalChannel().announce_rooms("Portal") == []


def test_the_core_finds_the_door_as_the_room_of_the_channel():
    channel = plugin_registry.get_channel("portal")
    assert channel is not None and channel.speaks_in_rooms and not channel.markdown_output
    assert message_processor.announces_in_rooms("portal")
    assert message_processor.resolve_announce_targets("portal", "*") == ["Portal"]
    assert message_processor.resolve_announce_targets("portal", "Küche") == []


# ---- the settings of the camera ---------------------------------------------------------------------------------


def test_the_camera_of_the_settings_has_the_defaults_for_what_the_form_leaves_empty(door):
    camera = config.camera_from_settings()
    assert camera == backchannel.Camera("camera.test", 554, "user", "secret", "h264Preview_01_main", "h264Preview_01_sub")


def test_the_camera_of_the_settings_takes_what_the_form_sets(door, monkeypatch):
    monkeypatch.setenv("PORTAL_CAMERA_PORT", "8554")
    monkeypatch.setenv("PORTAL_SPEAKER_STREAM", "speaker")
    monkeypatch.setenv("PORTAL_MIC_STREAM", "mic")
    assert config.camera_from_settings() == backchannel.Camera("camera.test", 8554, "user", "secret", "speaker", "mic")


@pytest.mark.parametrize(("missing", "named"), [
    ("PORTAL_CAMERA_HOST", "host"), ("PORTAL_CAMERA_USER", "user"), ("PORTAL_CAMERA_PASSWORD", "password"),
])
def test_a_camera_without_host_user_or_password_is_not_configured_and_says_which(door, monkeypatch, missing, named):
    monkeypatch.delenv(missing)
    assert not PortalChannel().is_configured()
    with pytest.raises(ValueError, match=named):
        config.camera_from_settings()


def test_the_channel_is_configured_with_host_user_and_password(door):
    assert PortalChannel().is_configured()


def test_the_form_has_its_own_variables_and_keeps_the_password_secret():
    fields = {field.env_key: field for field in PortalChannel().credential_fields}
    assert set(fields) == {
        "PORTAL_CAMERA_HOST", "PORTAL_CAMERA_PORT", "PORTAL_SPEAKER_STREAM", "PORTAL_MIC_STREAM", "PORTAL_CAMERA_USER",
        "PORTAL_CAMERA_PASSWORD", "PORTAL_ROOM", "PORTAL_LANGUAGE",
    }
    assert fields["PORTAL_CAMERA_PASSWORD"].is_secret and not fields["PORTAL_CAMERA_USER"].is_secret


# ---- send_reply -------------------------------------------------------------------------------------------------


def test_the_text_is_synthesised_and_said_at_the_door_as_8_khz_samples_with_silence_around_it(door):
    run(PortalChannel().send_reply(reply(), system_turn()))
    assert len(door.said) == 1
    camera, samples = door.said[0]
    assert camera.host == "camera.test"
    expected = (config.LEAD_SILENCE_S + 1.0 + config.TAIL_SILENCE_S) * backchannel.SEND_RATE
    assert abs(len(samples) - expected) <= 16                   # one second of speech at 48 kHz became 8 kHz
    lead = int(config.LEAD_SILENCE_S * backchannel.SEND_RATE)
    assert samples[:lead] == [0] * lead and samples[-lead:] == [0] * lead and max(samples) > 6000
    assert door.tts.speaks[0]["text"] == "Hallo an der Tür." and door.tts.speaks[0]["language"] == "de"


def test_the_language_of_the_form_is_the_language_of_the_speech(door, monkeypatch):
    monkeypatch.setenv("PORTAL_LANGUAGE", "en")
    run(PortalChannel().send_reply(reply(), system_turn()))
    assert door.tts.speaks[0]["language"] == "en"


def test_a_camera_that_cannot_be_reached_is_an_error_not_a_silent_success(door):
    door.error = ConnectionRefusedError("camera.test:554")
    with pytest.raises(ConnectionRefusedError):
        run(PortalChannel().send_reply(reply(), system_turn()))


def test_a_camera_without_backchannel_is_an_error(door):
    door.error = backchannel.BackchannelError("The camera offers no backchannel track")
    with pytest.raises(backchannel.BackchannelError, match="no backchannel"):
        run(PortalChannel().send_reply(reply(), system_turn()))


def test_a_tts_service_that_cannot_speak_is_an_error_and_the_door_stays_silent(door):
    door.tts.script = [503]
    with pytest.raises(RuntimeError, match="nothing spoken"):
        run(PortalChannel().send_reply(reply(), system_turn()))
    assert door.said == []


def test_a_speech_that_breaks_off_is_not_said_half(door):
    door.tts.script = [audio_frame(ONE_SECOND_OF_SPEECH) + error_frame("boom", "the engine fell over")]
    with pytest.raises(RuntimeError, match="broke off"):
        run(PortalChannel().send_reply(reply(), system_turn()))
    assert door.said == []


def test_a_camera_that_is_not_set_up_costs_no_speech(door, monkeypatch):
    monkeypatch.delenv("PORTAL_CAMERA_HOST")
    with pytest.raises(ValueError, match="host"):
        run(PortalChannel().send_reply(reply(), system_turn()))
    assert door.tts.speaks == [] and door.said == []


def test_every_announcement_is_its_own_send(door):
    channel = PortalChannel()
    run(channel.send_reply(reply("Erste Ansage."), system_turn()))
    run(channel.send_reply(reply("Zweite Ansage."), system_turn()))
    assert len(door.said) == 2


# ---- the way to send_reply --------------------------------------------------------------------------------------


def test_an_announcement_to_the_channel_reaches_the_door_and_reports_failure(door, monkeypatch):
    monkeypatch.setattr(plugin_registry, "require_channel_on", lambda name: None)

    async def announce() -> bool:
        return await message_processor.announce_to_channel(
            "portal", "Portal", "Es hat geklingelt.", session_id=None, sender=Sender("Horarium", "aifred"),
        )

    assert run(announce()) is True and len(door.said) == 1
    door.error = ConnectionRefusedError("camera.test:554")
    assert run(announce()) is False
