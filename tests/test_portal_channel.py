"""Portal channel: its rooms (one per door), the lock per door and ``send_reply`` (text -> TTS service -> 8 kHz samples ->
one backchannel session per announcement, sent from the first finished sentence on) and ``play_recording`` (WAV file ->
8 kHz samples -> the same send) with the fake TTS service and without a camera. Most tests take the camera's speaker as
a stand-in that reads the stream at once; the sending in real time (the backchannel opens with the first piece, a late
piece, a cancellation) is the last section, with the real ``send`` on a recording session. The table of the doors and
their passwords: ``test_portal_doors.py``."""

import asyncio
import io
import math
import re
import struct
import threading
import time
import wave
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest
from fake_portal_microphone import (
    FakeMicrophone,
    install_microphone,
    install_recognition,
    install_stand_in_ffmpeg,
    short_end_silence,
    stream,
    use_setting,
)
from fake_portal_session import SILENT_PAYLOAD, FakeSession, install_session
from fake_tts_service import (
    FakeTTSService,
    audio_frame,
    catalog_row,
    error_frame,
    install_fake_service,
    summary_frame,
)

from aifred.lib import calibration_gate, message_processor, plugin_registry, speech_synthesis
from aifred.lib.credential_broker import broker
from aifred.lib.envelope import InboundMessage, OutboundMessage, ReplyPart
from aifred.lib.pcm_buffer import TTSBuffer
from aifred.lib.tts_voices import Sender
from aifred.plugins.channels import portal_channel
from aifred.plugins.channels.portal_channel import PortalChannel, backchannel, config, doors, listening, speech

FRONT_DOOR = {"name": "Portal", "host": "camera.test", "port": "", "speaker_stream": "", "mic_stream": "", "user": "user", "password": "secret"}
GARDEN_DOOR = {**FRONT_DOOR, "name": "Garten", "host": "garden.test"}
# The settings of the announcement the tests run with (the form's defaults, set explicitly by the fixture ``door``).
LEAD_SILENCE_S = TAIL_SILENCE_S = 0.5
ECHO_TAIL_S = 0.8
PADDING = backchannel.PACKET_SAMPLES + 16      # the last packet is padded to 20 ms, and 48 kHz to 8 kHz is not exact
ONE_SECOND_OF_SPEECH = struct.pack("<48000h", *(int(8000 * math.sin(2 * math.pi * 440 * n / 48000)) for n in range(48000)))


def run(coro):
    return asyncio.run(coro)


async def fake_convert(path: str, label: str) -> bytes:
    return Path(path).read_bytes()


class Door:
    """What the camera got: every announcement as (camera, samples; the last packet is padded to its 160 samples); ``error``
    makes the next one fail; ``calls`` counts the backchannels opened. The stand-in reads the stream as fast as it is
    made, not in real time. ``tts`` is the service behind the channel."""

    def __init__(self, tts: FakeTTSService) -> None:
        self.tts = tts
        self.said: list[tuple[backchannel.Camera, list[int]]] = []
        self.error: Exception | None = None
        self.calls = 0
        self.connect_timeouts: list[float] = []     # the time limit each announcement gave its connection

    def speak(
        self, camera: backchannel.Camera, source: backchannel.SampleStream, stop: threading.Event, connect_timeout_s: float,
    ) -> backchannel.Spoken:
        self.calls += 1
        self.connect_timeouts.append(connect_timeout_s)
        if self.error is not None:
            raise self.error
        samples: list[int] = []
        while not stop.is_set() and (packet := source.next_packet()) is not None:
            if packet[1]:
                time.sleep(0.001)                      # the speech is still being made
            else:
                samples += packet[0]
        self.said.append((camera, samples))
        return backchannel.Spoken(0.14, backchannel.Sent(time.monotonic(), time.monotonic(), len(samples) / backchannel.SEND_RATE, 0.0, stop.is_set()))


@pytest.fixture
def door(monkeypatch, tmp_path, portal_doors):
    """The door named Portal set up, the fake TTS service behind the channel, the camera's speaker as ``Door``."""
    save_doors(FRONT_DOOR)
    monkeypatch.delenv("PORTAL_LANGUAGE", raising=False)
    use_setting(monkeypatch, config.LEAD_SILENCE_MS, LEAD_SILENCE_S * 1000)
    use_setting(monkeypatch, config.TAIL_SILENCE_MS, TAIL_SILENCE_S * 1000)
    use_setting(monkeypatch, config.ECHO_TAIL_MS, ECHO_TAIL_S * 1000)
    for tone in config.TONES:          # the speech alone; the tones around it: the tests of the tones switch them on
        monkeypatch.setenv(tone.env_key, config.TONE_OFF)
    fake = FakeTTSService([catalog_row("xtts")])
    install_fake_service(monkeypatch, tmp_path, fake)
    monkeypatch.setattr(speech_synthesis, "convert_to_pcm", fake_convert)
    fake.script = [audio_frame(ONE_SECOND_OF_SPEECH) + summary_frame()]
    recorder = Door(fake)
    monkeypatch.setattr(portal_channel, "speak", recorder.speak)
    return recorder


def recording(path: Path, seconds: float = 1.0, rate: int = 16000) -> str:
    """A WAV file of the kind an intercom recording is (16 kHz mono, a tone), ``seconds`` long; returns its path."""
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(struct.pack(f"<{round(seconds * rate)}h", *(int(8000 * math.sin(2 * math.pi * 440 * n / rate)) for n in range(round(seconds * rate)))))
    return str(path)


def save_doors(*rows: dict) -> None:
    doors_table = next(table for table in PortalChannel().table_settings if table.key == "doors")
    doors_table.save(list(rows))


def reply(text: str = "Hallo an der Tür.", agent: str = "aifred", room: str = "Portal", **metadata) -> OutboundMessage:
    """What announce_to_channel hands the channel: the text and who says it."""
    return OutboundMessage(
        channel="portal", channel_id=room, recipient=room, text=text, metadata=metadata,
        parts=[ReplyPart(agent, text)],
    )


def system_turn() -> InboundMessage:
    return InboundMessage(channel="portal", channel_id="Portal", sender="system", text="", timestamp=datetime.now())


@pytest.fixture
def logged(monkeypatch) -> list[str]:
    """The channel's log lines, as the test reads them (why the door does not listen after a recording)."""
    lines: list[str] = []

    def channel_log(self: PortalChannel, message: str, level: str = "info") -> None:
        lines.append(message)

    monkeypatch.setattr(PortalChannel, "channel_log", channel_log)
    return lines


def play_back_into(back: list[tuple]):
    """The way back of the door's answer as a stand-in for ``play_recording_in_room``: it records per call the channel
    and room it went to, the file's bytes and path (read at once: the file is gone afterwards), the label and where
    the answer says it came from."""
    async def play_back(channel_name, room, wav_path, label, reply_to=None):
        back.append((channel_name, room, Path(wav_path).read_bytes(), label, reply_to, wav_path))

    return play_back


# ---- the rooms --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["", "*", "Portal", " Portal "])
def test_an_announcement_to_all_or_to_the_door_is_spoken_at_the_door(door, target):
    assert PortalChannel().announce_rooms(target) == ["Portal"]


@pytest.mark.parametrize("target", ["@haus", "Küche", "portal", "Tür"])
def test_any_other_room_is_not_reached(door, target):
    assert PortalChannel().announce_rooms(target) == []


def test_every_door_is_a_room_and_an_announcement_to_all_reaches_all_of_them(door):
    save_doors(FRONT_DOOR, GARDEN_DOOR)
    channel = PortalChannel()
    assert channel.announce_rooms("") == ["Portal", "Garten"] and channel.announce_rooms("*") == ["Portal", "Garten"]
    assert channel.announce_rooms("Garten") == ["Garten"] and channel.announce_rooms(" Portal ") == ["Portal"]
    assert channel.announce_rooms("Keller") == [] and channel.announce_rooms("portal") == []


def test_without_doors_there_is_no_room(portal_doors):
    assert PortalChannel().announce_rooms("*") == [] and PortalChannel().announce_rooms("Portal") == []


def test_the_core_finds_the_doors_as_the_rooms_of_the_channel(door):
    save_doors(FRONT_DOOR, GARDEN_DOOR)
    channel = plugin_registry.get_channel("portal")
    assert channel is not None and channel.speaks_in_rooms and not channel.markdown_output
    assert message_processor.announces_in_rooms("portal")
    assert message_processor.resolve_announce_targets("portal", "*") == ["Portal", "Garten"]
    assert message_processor.resolve_announce_targets("portal", "Garten") == ["Garten"]
    assert message_processor.resolve_announce_targets("portal", "Küche") == []


def test_the_end_silence_is_a_whole_number_field_of_milliseconds_with_the_pucks_default():
    fields = {field.env_key: field for field in PortalChannel().credential_fields}
    end = fields["PORTAL_END_SILENCE_MS"]
    assert end.default == "3000" and end.number is not None and end.number.integer and not end.is_secret


# ---- send_reply -------------------------------------------------------------------------------------------------


def test_the_text_is_synthesised_and_said_at_the_door_as_8_khz_samples_with_silence_around_it(door):
    run(PortalChannel().send_reply(reply(), system_turn()))
    assert len(door.said) == 1
    camera, samples = door.said[0]
    assert camera.host == "camera.test" and camera.password == "secret"
    expected = (LEAD_SILENCE_S + 1.0 + TAIL_SILENCE_S) * backchannel.SEND_RATE
    assert abs(len(samples) - expected) <= PADDING                   # one second of speech at 48 kHz became 8 kHz
    lead = int(LEAD_SILENCE_S * backchannel.SEND_RATE)
    assert samples[:lead] == [0] * lead and samples[-lead:] == [0] * lead and max(samples) > 6000
    assert door.tts.speaks[0]["text"] == "Hallo an der Tür." and door.tts.speaks[0]["language"] == "de"


def test_the_silence_before_and_after_the_announcement_is_the_forms(door, monkeypatch):
    use_setting(monkeypatch, config.LEAD_SILENCE_MS, 200)
    use_setting(monkeypatch, config.TAIL_SILENCE_MS, 1000)
    run(PortalChannel().send_reply(reply(), system_turn()))
    (_, samples), = door.said
    lead, tail = int(0.2 * backchannel.SEND_RATE), int(1.0 * backchannel.SEND_RATE)
    assert abs(len(samples) - (0.2 + 1.0 + 1.0) * backchannel.SEND_RATE) <= PADDING
    assert samples[:lead] == [0] * lead and max(samples[lead:lead + 2000]) > 6000        # the speech follows the lead at once
    assert samples[-tail:] == [0] * tail and max(samples[-tail - 2000:-tail]) > 6000


def test_the_silence_is_read_for_each_announcement(door, monkeypatch):
    channel = PortalChannel()
    run(channel.send_reply(reply(), system_turn()))
    use_setting(monkeypatch, config.LEAD_SILENCE_MS, 100)
    use_setting(monkeypatch, config.TAIL_SILENCE_MS, 100)
    run(channel.send_reply(reply(), system_turn()))
    (_, first), (_, second) = door.said
    assert abs(len(first) - len(second) - 0.8 * backchannel.SEND_RATE) <= 2 * PADDING        # 0.4 s less before and after


def test_the_connection_to_the_camera_gets_the_time_limit_of_the_form_for_each_announcement(door, monkeypatch):
    channel = PortalChannel()
    run(channel.send_reply(reply(), system_turn()))
    use_setting(monkeypatch, config.CONNECT_TIMEOUT_S, 4.5)
    run(channel.send_reply(reply(), system_turn()))
    assert door.connect_timeouts == [10.0, 4.5]


def test_the_sound_at_a_quieter_door_is_scaled_by_its_volume(door):
    run(PortalChannel().send_reply(reply(), system_turn()))
    full = door.said[0][1]
    save_doors({**FRONT_DOOR, "volume": 50, "password": ""})
    run(PortalChannel().send_reply(reply(), system_turn()))
    half = door.said[1][1]
    assert len(half) == len(full) and max(half) == round(max(full) * 0.5) and min(half) == round(min(full) * 0.5)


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


def test_a_tts_service_that_cannot_speak_is_an_error_and_the_backchannel_is_never_opened(door):
    door.tts.script = [503]
    with pytest.raises(RuntimeError, match="nothing spoken"):
        run(PortalChannel().send_reply(reply(), system_turn()))
    assert door.said == [] and door.calls == 0


def test_a_speech_that_breaks_off_is_said_as_far_as_it_came_and_the_caller_gets_the_error(door):
    door.tts.script = [audio_frame(ONE_SECOND_OF_SPEECH) + error_frame("boom", "the engine fell over")]
    channel = PortalChannel()
    with pytest.raises(RuntimeError, match="broke off"):
        run(channel.send_reply(reply(), system_turn()))
    (_, samples), = door.said                                   # the second that was made went out, the rest is not made up
    assert abs(len(samples) - (LEAD_SILENCE_S + 1.0 + TAIL_SILENCE_S) * backchannel.SEND_RATE) <= PADDING
    assert channel._speaking["Portal"].until != math.inf         # and the door is not deaf for ever


# ---- the tones before and after (as the puck's notification_wav and notification_end_wav) ------------------------------


def with_the_tones_of_the_puck(monkeypatch) -> tuple[list[int], list[int]]:
    """The tones as an empty form gives them (the defaults: Dong-Ding before, Ding-Dong after), as the door gets them."""
    for tone in config.TONES:
        monkeypatch.delenv(tone.env_key, raising=False)
    return speech.tone_samples(config.START_TONE), speech.tone_samples(config.END_TONE)


def test_the_tones_are_the_pucks_by_default_and_every_file_of_the_sounds_or_off_in_the_form(monkeypatch):
    for tone in config.TONES:
        monkeypatch.delenv(tone.env_key, raising=False)
    assert config.tone_file(config.START_TONE) == config.SOUND_FOLDER / "Dong-Ding.wav"
    assert config.tone_file(config.END_TONE) == config.SOUND_FOLDER / "Ding-Dong.wav"
    fields = {field.env_key: field for field in PortalChannel().credential_fields}
    for tone in config.TONES:
        field = fields[tone.env_key]
        assert field.default == tone.default and field.group == "tones"
        assert [value for value, _ in field.options or []] == [
            config.TONE_OFF, "Ding-Dong.wav", "Ding.wav", "Dong-Ding.wav", "Dong.wav", "ping.wav", "pong.wav",
        ]
    monkeypatch.setenv(config.END_TONE.env_key, config.TONE_OFF)
    assert config.tone_file(config.END_TONE) is None and speech.tone_samples(config.END_TONE) == []
    monkeypatch.setenv(config.START_TONE.env_key, "ping.wav")
    assert config.tone_file(config.START_TONE) == config.SOUND_FOLDER / "ping.wav"


def test_the_door_says_the_start_tone_then_the_speech_then_the_end_tone(door, monkeypatch):
    start, end = with_the_tones_of_the_puck(monkeypatch)
    assert len(start) > 0.5 * backchannel.SEND_RATE and len(end) > 0.5 * backchannel.SEND_RATE
    run(PortalChannel().send_reply(reply(), system_turn()))
    (_, samples), = door.said
    lead, tail = int(LEAD_SILENCE_S * backchannel.SEND_RATE), int(TAIL_SILENCE_S * backchannel.SEND_RATE)
    assert abs(len(samples) - (lead + len(start) + backchannel.SEND_RATE + len(end) + tail)) <= PADDING
    assert samples[lead:lead + len(start)] == start                      # the door's volume is 100 %: as the file is
    speech_end = lead + len(start) + backchannel.SEND_RATE
    assert max(samples[lead + len(start):speech_end - PADDING]) > 6000
    ending = samples[speech_end - PADDING:]
    at = next(index for index in range(len(ending)) if ending[index:index + len(end)] == end)   # the end tone, whole
    assert ending[at + len(end):at + len(end) + tail] == [0] * tail


def test_the_start_tone_goes_out_before_the_speech_is_made(door, monkeypatch):
    start, _ = with_the_tones_of_the_puck(monkeypatch)
    channel, released = PortalChannel(), asyncio.Event()

    async def slow_speech():
        await released.wait()
        yield [5000] * 800

    async def scenario():
        task = asyncio.create_task(channel._say_at_door("Portal", "test", slow_speech()))
        await until(lambda: door.calls == 1)          # the backchannel is open while the speech is not there yet
        released.set()
        await task

    run(scenario())
    (_, samples), = door.said
    lead = int(LEAD_SILENCE_S * backchannel.SEND_RATE)
    assert samples[lead:lead + len(start)] == start


def test_a_speech_that_breaks_off_gets_no_end_tone(door, monkeypatch):
    start, _ = with_the_tones_of_the_puck(monkeypatch)
    door.tts.script = [audio_frame(ONE_SECOND_OF_SPEECH) + error_frame("boom", "the engine fell over")]
    with pytest.raises(RuntimeError, match="broke off"):
        run(PortalChannel().send_reply(reply(), system_turn()))
    (_, samples), = door.said
    lead, tail = int(LEAD_SILENCE_S * backchannel.SEND_RATE), int(TAIL_SILENCE_S * backchannel.SEND_RATE)
    assert abs(len(samples) - (lead + len(start) + backchannel.SEND_RATE + tail)) <= PADDING


def test_with_the_start_tone_a_tts_service_that_cannot_speak_is_the_tone_alone_and_an_error(door, monkeypatch):
    """The tone is out before the speech is asked for: what cannot be said ends after it, without the end tone."""
    start, _ = with_the_tones_of_the_puck(monkeypatch)
    door.tts.script = [503]
    channel = PortalChannel()
    with pytest.raises(RuntimeError, match="nothing spoken"):
        run(channel.send_reply(reply(), system_turn()))
    (_, samples), = door.said
    lead, tail = int(LEAD_SILENCE_S * backchannel.SEND_RATE), int(TAIL_SILENCE_S * backchannel.SEND_RATE)
    assert abs(len(samples) - (lead + len(start) + tail)) <= PADDING
    assert channel._speaking["Portal"].until != math.inf


def test_a_recording_gets_the_tones_too(door, monkeypatch, tmp_path):
    start, end = with_the_tones_of_the_puck(monkeypatch)
    run(PortalChannel().play_recording("Portal", recording(tmp_path / "message.wav"), "intercom"))
    (_, samples), = door.said
    lead, tail = int(LEAD_SILENCE_S * backchannel.SEND_RATE), int(TAIL_SILENCE_S * backchannel.SEND_RATE)
    assert samples[lead:lead + len(start)] == start
    assert abs(len(samples) - (lead + len(start) + backchannel.SEND_RATE + len(end) + tail)) <= PADDING


def test_a_tone_whose_file_is_gone_is_an_error_not_silence(door, monkeypatch):
    monkeypatch.setenv(config.START_TONE.env_key, "gibt-es-nicht.wav")
    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        run(PortalChannel().send_reply(reply(), system_turn()))
    assert door.calls == 0


def test_the_tones_alone_are_no_announcement(monkeypatch):
    async def nothing():
        return
        yield []

    async def scenario():
        pieces = speech.with_tones(nothing(), [1] * 10, [2] * 10)
        assert await anext(pieces) == [1] * 10
        with pytest.raises(RuntimeError, match="nothing spoken"):
            await anext(pieces)

    run(scenario())


def test_closing_the_tones_closes_the_speech_inside():
    closed = []

    async def endless():
        try:
            while True:
                yield [0]
        finally:
            closed.append(True)

    async def scenario():
        pieces = speech.with_tones(endless(), [1], [2])
        await anext(pieces)
        await anext(pieces)
        await pieces.aclose()

    run(scenario())
    assert closed == [True]


def test_a_door_that_is_not_set_up_costs_no_speech_and_the_error_names_it(door):
    with pytest.raises(KeyError, match="Keller"):
        run(PortalChannel().send_reply(reply(room="Keller"), system_turn()))
    assert door.tts.speaks == [] and door.said == []


def test_a_door_without_its_password_costs_no_speech(door):
    broker.forget(doors.password_service("Portal"), "password")
    with pytest.raises(ValueError, match="Portal"):
        run(PortalChannel().send_reply(reply(), system_turn()))
    assert door.tts.speaks == [] and door.said == []


def test_the_text_is_said_at_the_door_the_message_names(door):
    save_doors(FRONT_DOOR, GARDEN_DOOR)
    channel = PortalChannel()
    run(channel.send_reply(reply("Im Garten.", room="Garten"), system_turn()))
    run(channel.send_reply(reply("Vorne."), system_turn()))
    assert [camera.host for camera, _ in door.said] == ["garden.test", "camera.test"]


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
    assert run(message_processor.announce_to_channel(
        "portal", "Keller", "Es hat geklingelt.", session_id=None, sender=Sender("Horarium", "aifred"),
    )) is False


# ---- one announcement at a time per door ------------------------------------------------------------------------


def gated_speak(door: Door, monkeypatch, doors_in_speak: threading.Barrier | None = None):
    """The camera's speaker as a function that holds each announcement until ``gate`` opens (and, with ``doors_in_speak``,
    until all the doors it waits for are inside at once). Returns the gate and the most announcements that were inside at
    a time per host."""
    gate = threading.Event()
    inside: dict[str, int] = {}
    peak: dict[str, int] = {}
    guard = threading.Lock()

    def speak(
        camera: backchannel.Camera, source: backchannel.SampleStream, stop: threading.Event, connect_timeout_s: float,
    ) -> backchannel.Spoken:
        with guard:
            inside[camera.host] = inside.get(camera.host, 0) + 1
            peak[camera.host] = max(peak.get(camera.host, 0), inside[camera.host])
        if doors_in_speak is not None:
            doors_in_speak.wait(timeout=5)       # BrokenBarrierError when the other door is not in at the same time
        gate.wait(timeout=5)
        with guard:
            inside[camera.host] -= 1
        return door.speak(camera, source, stop, connect_timeout_s)

    monkeypatch.setattr(portal_channel, "speak", speak)
    return gate, peak


def test_two_announcements_at_one_door_run_one_after_the_other(door, monkeypatch):
    gate, peak = gated_speak(door, monkeypatch)

    async def scenario() -> None:
        channel = PortalChannel()
        first = asyncio.create_task(channel.send_reply(reply("Erste."), system_turn()))
        second = asyncio.create_task(channel.send_reply(reply("Zweite."), system_turn()))
        while not peak:                              # the first is at the camera, held by the gate
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.3)
        assert len(door.tts.speaks) == 1 and not second.done()     # the second waits for its turn, even for its speech
        gate.set()
        await asyncio.gather(first, second)

    run(asyncio.wait_for(scenario(), 20))
    assert peak == {"camera.test": 1} and len(door.said) == 2 and len(door.tts.speaks) == 2


def test_announcements_at_different_doors_run_at_the_same_time(door, monkeypatch):
    save_doors(FRONT_DOOR, GARDEN_DOOR)
    gate, _ = gated_speak(door, monkeypatch, threading.Barrier(2))
    gate.set()

    async def scenario() -> None:
        channel = PortalChannel()
        await asyncio.gather(
            channel.send_reply(reply("Vorne."), system_turn()),
            channel.send_reply(reply("Hinten.", room="Garten"), system_turn()),
        )

    run(asyncio.wait_for(scenario(), 20))       # a lock over all doors would break the barrier: one door waits in vain
    assert sorted(camera.host for camera, _ in door.said) == ["camera.test", "garden.test"]


# ---- play_recording ---------------------------------------------------------------------------------------------


def test_a_recording_is_converted_to_8_khz_and_said_at_the_door_with_silence_around_it(door, tmp_path):
    run(PortalChannel().play_recording("Portal", recording(tmp_path / "durchsage.wav"), "FreeEcho.2 Büro"))
    (camera, samples), = door.said
    assert camera.host == "camera.test" and camera.password == "secret"
    expected = (LEAD_SILENCE_S + 1.0 + TAIL_SILENCE_S) * backchannel.SEND_RATE
    assert abs(len(samples) - expected) <= PADDING
    lead = int(LEAD_SILENCE_S * backchannel.SEND_RATE)
    assert samples[:lead] == [0] * lead and samples[-lead:] == [0] * lead and max(samples) > 6000
    assert door.tts.speaks == []                       # a recording is no speech: the TTS service is not asked


def test_a_recording_goes_to_the_door_it_names(door, tmp_path):
    save_doors(FRONT_DOOR, GARDEN_DOOR)
    run(PortalChannel().play_recording("Garten", recording(tmp_path / "a.wav"), "test"))
    assert [camera.host for camera, _ in door.said] == ["garden.test"]


def test_a_recording_for_a_door_that_is_not_set_up_is_an_error_and_nothing_is_converted(door, tmp_path):
    with pytest.raises(KeyError, match="Keller"):
        run(PortalChannel().play_recording("Keller", str(tmp_path / "missing.wav"), "test"))     # ffmpeg would fail on the file
    assert door.said == []


def test_a_recording_that_cannot_be_converted_is_an_error_and_the_door_stays_silent(door, tmp_path):
    (tmp_path / "broken.wav").write_bytes(b"not audio")
    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        run(PortalChannel().play_recording("Portal", str(tmp_path / "broken.wav"), "test"))
    assert door.said == []


def test_a_camera_that_cannot_be_reached_is_an_error_for_a_recording_too(door, tmp_path):
    door.error = ConnectionRefusedError("camera.test:554")
    with pytest.raises(ConnectionRefusedError):
        run(PortalChannel().play_recording("Portal", recording(tmp_path / "a.wav"), "test"))


def test_a_recording_and_a_spoken_text_at_one_door_run_one_after_the_other(door, monkeypatch, tmp_path):
    gate, peak = gated_speak(door, monkeypatch)
    wav = recording(tmp_path / "a.wav")

    async def scenario() -> None:
        channel = PortalChannel()
        first = asyncio.create_task(channel.play_recording("Portal", wav, "test"))
        second = asyncio.create_task(channel.send_reply(reply("Danach."), system_turn()))
        while not peak:                              # the recording is at the camera, held by the gate
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.3)
        assert door.tts.speaks == [] and not second.done()     # the text waits for its turn, even for its speech
        gate.set()
        await asyncio.gather(first, second)

    run(asyncio.wait_for(scenario(), 20))
    assert peak == {"camera.test": 1} and len(door.said) == 2


def test_the_core_offers_the_doors_as_rooms_for_recordings_and_plays_there(door, channels_on, tmp_path):
    save_doors(FRONT_DOOR, GARDEN_DOOR)
    channels_on("portal")
    assert PortalChannel.plays_recordings is True
    assert message_processor.recording_rooms_of_other_channels("freeecho2") == [("portal", "Portal"), ("portal", "Garten")]
    run(message_processor.play_recording_in_room("portal", "Garten", recording(tmp_path / "a.wav"), "test"))
    assert [camera.host for camera, _ in door.said] == ["garden.test"]


def test_a_recording_from_a_room_is_answered_back_into_that_room(door, monkeypatch, tmp_path, logged):
    """The door listens once within the answer wait; what the visitor says goes back to the room the recording came
    from, as a recording of their voice — and the temporary file is gone afterwards."""
    short_end_silence(monkeypatch)
    use_setting(monkeypatch, config.VISIT_ANSWER_WAIT_S, 5)
    install_microphone(monkeypatch, stream([(-50.0, 1.5), (-30.0, 1.0), (-50.0, 2.0)], time.monotonic() - 10.0))
    recognition = install_recognition(monkeypatch, "Ich suche Herrn Peuqui.")
    back: list[tuple] = []
    monkeypatch.setattr(message_processor, "play_recording_in_room", play_back_into(back))
    channel = PortalChannel()

    async def scenario() -> None:
        await channel.play_recording(
            "Portal", recording(tmp_path / "durchsage.wav"), "FreeEcho.2 Büro", reply_to=("freeecho2", "Büro"),
        )
        await channel._visits["Portal"]       # the listening runs to its end inside the loop

    run(scenario())

    assert len(door.said) == 1                                # the recording played at the door
    (channel_name, room, wav_bytes, label, reply_to, wav_path), = back
    assert (channel_name, room, label, reply_to) == ("freeecho2", "Büro", "Portal", ("portal", "Portal"))
    with wave.open(io.BytesIO(wav_bytes), "rb") as answer:
        assert (answer.getnchannels(), answer.getsampwidth(), answer.getframerate()) == (1, 2, 16000)
        assert answer.readframes(answer.getnframes()) == recognition.asked[0]["frames"]   # the visitor's voice
    assert not Path(wav_path).exists()                        # the temporary file is gone
    assert "Portal" not in channel._visits                    # the door is free again
    assert "listens once for an answer" in logged[-2] and "was played back" in logged[-1]


def test_without_an_answer_nothing_goes_back(door, monkeypatch, tmp_path, logged):
    use_setting(monkeypatch, config.VISIT_ANSWER_WAIT_S, 2)
    install_microphone(monkeypatch, stream([(-50.0, 30.0)], time.monotonic() - 10.0))   # background only
    install_recognition(monkeypatch)

    async def scenario() -> None:
        back: list[tuple] = []
        monkeypatch.setattr(message_processor, "play_recording_in_room", play_back_into(back))
        channel = PortalChannel()
        await channel.play_recording("Portal", recording(tmp_path / "a.wav"), "test", reply_to=("freeecho2", "Büro"))
        await channel._visits["Portal"]       # the wait runs out inside the loop
        assert back == [] and len(door.said) == 1
        assert "no answer within" in logged[-1] and "Portal" not in channel._visits

    run(scenario())


def test_the_switch_off_the_door_plays_but_does_not_listen(door, monkeypatch, tmp_path, logged):
    monkeypatch.setenv(broker.get_env_key(config.SERVICE, config.REPLY_LISTEN), config.VISIT_OFF)
    install_microphone(monkeypatch, stream([(-50.0, 1.5), (-30.0, 1.0), (-50.0, 2.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch, "Ich suche Herrn Peuqui.")

    async def scenario() -> None:
        back: list[tuple] = []
        monkeypatch.setattr(message_processor, "play_recording_in_room", play_back_into(back))
        await PortalChannel().play_recording("Portal", recording(tmp_path / "a.wav"), "test", reply_to=("freeecho2", "Büro"))
        assert FakeMicrophone.opened == [] and back == []       # not listened, nothing went back
        assert len(door.said) == 1                              # the recording played as without reply_to
        assert "the switch for the answer is off" in logged[-1]

    run(scenario())


def test_an_empty_switch_field_listens(door, monkeypatch, tmp_path, logged):
    """An empty field is ON (the field's default), unlike the visit's switch."""
    monkeypatch.delenv(broker.get_env_key(config.SERVICE, config.REPLY_LISTEN), raising=False)
    install_microphone(monkeypatch, stream([(-50.0, 1.5), (-30.0, 1.0), (-50.0, 2.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch, "Ich suche Herrn Peuqui.")

    async def scenario() -> None:
        monkeypatch.setattr(message_processor, "play_recording_in_room", play_back_into([]))
        channel = PortalChannel()
        await channel.play_recording("Portal", recording(tmp_path / "a.wav"), "test", reply_to=("freeecho2", "Büro"))
        await channel._visits["Portal"]       # the listening and the way back run inside the loop
        assert len(FakeMicrophone.opened) == 1                  # the door listened

    run(scenario())


def test_a_busy_door_plays_but_does_not_listen(door, monkeypatch, tmp_path, logged):
    install_microphone(monkeypatch, stream([(-50.0, 1.5), (-30.0, 1.0), (-50.0, 2.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch, "Ich suche Herrn Peuqui.")

    async def scenario() -> None:
        channel = PortalChannel()
        hold = asyncio.Event()
        task: asyncio.Task = asyncio.create_task(hold.wait())
        channel._visits["Portal"] = task                        # something runs at the door
        back: list[tuple] = []
        monkeypatch.setattr(message_processor, "play_recording_in_room", play_back_into(back))
        try:
            await channel.play_recording("Portal", recording(tmp_path / "a.wav"), "test", reply_to=("freeecho2", "Büro"))
        finally:
            task.cancel()
            await asyncio.wait({task})
        assert FakeMicrophone.opened == [] and back == []
        assert len(door.said) == 1
        assert "something runs at the door" in logged[-1]
        assert channel._visits["Portal"] is task                # the visit holds the door, not the listening

    run(scenario())


def test_a_calibration_keeps_the_door_from_listening(door, monkeypatch, tmp_path, logged):
    """The answer's recognition would take exactly the GPU the measurement holds."""
    monkeypatch.setattr(calibration_gate, "is_calibration_active", lambda: True)
    install_microphone(monkeypatch, stream([(-50.0, 1.5), (-30.0, 1.0), (-50.0, 2.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch, "Ich suche Herrn Peuqui.")

    async def scenario() -> None:
        back: list[tuple] = []
        monkeypatch.setattr(message_processor, "play_recording_in_room", play_back_into(back))
        await PortalChannel().play_recording("Portal", recording(tmp_path / "a.wav"), "test", reply_to=("freeecho2", "Büro"))
        assert FakeMicrophone.opened == [] and back == []
        assert len(door.said) == 1                              # the recording played during the calibration
        assert "a calibration is running" in logged[-1]

    run(scenario())


def test_the_playing_returns_before_the_listening_ends(door, monkeypatch, tmp_path):
    """The caller of the announcement is not held up: play_recording is over while the door still listens."""
    install_microphone(monkeypatch, stream([(-50.0, 30.0)], time.monotonic() - 10.0))   # background only: nobody answers
    install_recognition(monkeypatch)

    async def scenario() -> None:
        monkeypatch.setattr(message_processor, "play_recording_in_room", play_back_into([]))
        channel = PortalChannel()
        playing = asyncio.create_task(
            channel.play_recording("Portal", recording(tmp_path / "a.wav"), "test", reply_to=("freeecho2", "Büro")),
        )
        await until(lambda: FakeMicrophone.opened)
        assert playing.done()                                  # the announcement's caller went on
        listening = channel._visits["Portal"]
        assert not listening.done()                            # the door is still listening
        listening.cancel()
        await asyncio.wait({listening})

    run(asyncio.wait_for(scenario(), 20))


def test_switching_the_channel_off_ends_the_listening(door, monkeypatch, tmp_path):
    install_microphone(monkeypatch, stream([(-50.0, 30.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch)

    async def scenario() -> None:
        channel = PortalChannel()
        playing = asyncio.create_task(
            channel.play_recording("Portal", recording(tmp_path / "a.wav"), "test", reply_to=("freeecho2", "Büro")),
        )
        await until(lambda: FakeMicrophone.opened)
        await playing
        await channel.on_switched_off()
        assert "Portal" not in channel._visits

    run(asyncio.wait_for(scenario(), 20))
    assert all(microphone.closed for microphone in FakeMicrophone.opened)   # the microphone closed with the listening


def test_without_an_origin_the_door_plays_as_today(door, monkeypatch, tmp_path):
    install_microphone(monkeypatch, stream([(-50.0, 1.5), (-30.0, 1.0), (-50.0, 2.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch, "Ich suche Herrn Peuqui.")
    channel = PortalChannel()
    run(channel.play_recording("Portal", recording(tmp_path / "a.wav"), "test"))
    assert FakeMicrophone.opened == [] and len(door.said) == 1 and "Portal" not in channel._visits


def test_the_portal_reads_no_intent_from_the_words_at_the_door():
    """A visitor's words are never read for a mode switch or an addressee (turn_service skips the intent); the
    visit names its agent itself (metadata["wake_agent"])."""
    assert PortalChannel.reads_intent is False


def test_the_language_of_the_turns_at_the_door_is_the_form_language(monkeypatch):
    """A visitor's answer speaks the form's language (config.language), not the interface's."""
    monkeypatch.setenv("PORTAL_LANGUAGE", "en")
    assert PortalChannel().turn_language() == "en"
    monkeypatch.delenv("PORTAL_LANGUAGE", raising=False)
    assert PortalChannel().turn_language() == config.DEFAULT_LANGUAGE


# ---- half duplex: the door is deaf while it speaks, and listening at the door -----------------------------------


def test_the_door_is_marked_as_speaking_from_before_the_sending_until_a_tail_after_it(door, monkeypatch):
    channel = PortalChannel()
    seen: list[listening.Speaking] = []

    def speak_and_look(camera, source, stop, connect_timeout_s):
        seen.append(channel._speaking["Portal"])            # what the listening of the door sees while it is sent
        return door.speak(camera, source, stop, connect_timeout_s)

    monkeypatch.setattr(portal_channel, "speak", speak_and_look)
    assert "Portal" not in channel._speaking
    before = time.monotonic()
    run(channel.send_reply(reply(), system_turn()))
    after = time.monotonic()
    (during,) = seen
    assert before <= during.start <= after and during.until == math.inf and during.covers(after)
    ended = channel._speaking["Portal"]
    # The mark ends a tail after the sending: the stand-in is over when the call is, the sending of the camera is real time.
    assert ended.start == during.start and after - 0.05 <= ended.until - ECHO_TAIL_S <= time.monotonic()
    assert ended.covers(after + ECHO_TAIL_S / 2) and not ended.covers(time.monotonic() + ECHO_TAIL_S + 0.01)


def test_the_mark_ends_with_its_tail_when_the_sending_fails(door):
    door.error = ConnectionResetError("camera.test:554")        # the camera may have played a part of it
    channel = PortalChannel()
    before = time.monotonic()
    with pytest.raises(ConnectionResetError):
        run(channel.send_reply(reply(), system_turn()))
    marker = channel._speaking["Portal"]
    assert marker.until != math.inf       # the sending is over: no thread goes on, the tail runs from now
    assert before + ECHO_TAIL_S <= marker.until <= time.monotonic() + ECHO_TAIL_S


def test_the_deaf_time_after_the_sending_is_the_echo_tail_of_the_form(door, monkeypatch):
    use_setting(monkeypatch, config.ECHO_TAIL_MS, 2500)
    channel = PortalChannel()
    run(channel.send_reply(reply(), system_turn()))
    ended = channel._speaking["Portal"]
    assert 2.4 <= ended.until - time.monotonic() <= 2.5          # the sending is over now: the tail runs from here
    use_setting(monkeypatch, config.ECHO_TAIL_MS, 0)
    run(channel.send_reply(reply(), system_turn()))
    assert channel._speaking["Portal"].until <= time.monotonic()


def test_a_recording_marks_the_door_like_a_spoken_text(door, tmp_path):
    channel = PortalChannel()
    run(channel.play_recording("Portal", recording(tmp_path / "a.wav"), "test"))
    assert channel._speaking["Portal"].until != math.inf and channel._speaking["Portal"].until > time.monotonic() - 1


def test_a_text_that_cannot_be_made_leaves_the_door_unmarked(door):
    door.tts.script = [503]
    channel = PortalChannel()
    with pytest.raises(RuntimeError, match="nothing spoken"):
        run(channel.send_reply(reply(), system_turn()))
    assert "Portal" not in channel._speaking


def test_every_door_has_its_own_mark(door):
    save_doors(FRONT_DOOR, GARDEN_DOOR)
    channel = PortalChannel()
    run(channel.send_reply(reply("Im Garten.", room="Garten"), system_turn()))
    assert set(channel._speaking) == {"Garten"}


def test_the_listening_of_a_door_reads_the_mark_of_that_door(door):
    channel = PortalChannel()
    door_listening = channel.listen("Portal")
    assert door_listening._speaking() is None and door_listening.room == "Portal"
    run(channel.send_reply(reply(), system_turn()))
    assert door_listening._speaking() is channel._speaking["Portal"]


def test_a_door_that_is_not_set_up_cannot_be_listened_at(door):
    with pytest.raises(KeyError, match="Keller"):
        PortalChannel().listen("Keller")
    broker.forget(doors.password_service("Portal"), "password")
    with pytest.raises(ValueError, match="Portal"):
        PortalChannel().listen("Portal")


def test_what_the_door_says_does_not_come_back_as_an_utterance_but_what_a_visitor_says_after_it_does(door, monkeypatch):
    """The echo of the door's own voice (loud, 0.45 s after the sending) is discarded with the tail; the visitor who answers
    after the tail is heard."""
    channel = PortalChannel()

    def slow_speak(camera, source, stop, connect_timeout_s):
        time.sleep(1.5)                                      # the sending takes its time, as it does at the camera
        return door.speak(camera, source, stop, connect_timeout_s)

    monkeypatch.setattr(portal_channel, "speak", slow_speak)
    run(channel.send_reply(reply(), system_turn()))
    marker = channel._speaking["Portal"]
    echo = stream([(-50.0, 1.95), (-6.0, 1.0), (-50.0, 0.2)], marker.start - 1.5)       # loud from 0.45 s after the start
    visitor = stream([(-30.0, 1.0), (-50.0, 2.0)], marker.until + 0.3)
    short_end_silence(monkeypatch)
    assert echo[0].arrived < marker.start < echo[100].arrived < echo[-1].arrived < marker.until < visitor[0].arrived
    install_microphone(monkeypatch, [*echo, *visitor])
    recognition = install_recognition(monkeypatch, "Wer ist da?")

    async def scenario():
        async with channel.listen("Portal") as door_listening:
            return await door_listening.next_utterance(5.0)

    heard = run(scenario())
    assert heard is not None and heard.text == "Wer ist da?" and len(recognition.asked) == 1
    assert heard.utterance.started >= marker.until              # the echo made no utterance: the first is the visitor's


def test_the_script_hears_at_the_door_and_the_door_speaks_first_with_the_same_path_as_the_channel(door, monkeypatch, capsys):
    from aifred.plugins.channels.portal_channel.scripts import door_audio_test

    short_end_silence(monkeypatch)
    install_microphone(monkeypatch, stream([(-50.0, 1.5), (-30.0, 1.0), (-50.0, 2.0)], time.monotonic() - 10.0))
    install_recognition(monkeypatch, "Guten Tag")
    door_audio_test.hear(None, 2.0, "Hallo, hier ist AIfred.", [])
    shown = capsys.readouterr().out
    assert len(door.said) == 1 and door.tts.speaks[0]["text"] == "Hallo, hier ist AIfred."      # the door spoke first
    assert "Guten Tag" in shown and "text after" in shown and "1 utterance(s) with text" in shown


def test_the_script_hears_without_saying_anything_when_it_is_not_told_to(door, monkeypatch, capsys):
    from aifred.plugins.channels.portal_channel.scripts import door_audio_test

    install_microphone(monkeypatch, stream([(-50.0, 1.5)], time.monotonic() - 10.0))
    install_recognition(monkeypatch)
    door_audio_test.hear("Portal", 0.3, "", [])
    assert door.said == [] and door.tts.speaks == [] and "0 utterance(s)" in capsys.readouterr().out


def test_the_script_hears_only_through_the_door_of_the_table(door):
    from aifred.plugins.channels.portal_channel.scripts import door_audio_test

    with pytest.raises(ValueError, match="without --host, --password"):
        door_audio_test.hear(None, 1.0, "", ["host", "password"])
    save_doors()
    with pytest.raises(ValueError, match="needs a door"):
        door_audio_test.hear(None, 1.0, "", [])


# ---- the microphone runs only on request, and never longer than the request -------------------------------------


def running(processes) -> list[int]:
    return [process.pid for process in processes if process.poll() is None]


ENDLESS_STREAM = "sys.stdout.buffer.write(b'\\x01\\x00' * 320 * 50)\nsys.stdout.buffer.flush()\ntime.sleep(60)"


def test_no_microphone_process_runs_without_a_request(door, monkeypatch):
    started = install_stand_in_ffmpeg(monkeypatch, ENDLESS_STREAM)
    channel = PortalChannel()
    run(channel.listener_loop())                        # the channel's start: it runs nothing and opens nothing
    run(channel.send_reply(reply(), system_turn()))
    channel.listen("Portal")                            # asking for a Listening is not opening it
    assert started == []


def test_the_microphone_process_ends_with_the_listening(door, monkeypatch):
    started = install_stand_in_ffmpeg(monkeypatch, ENDLESS_STREAM)

    async def scenario():
        async with PortalChannel().listen("Portal"):
            assert len(started) == 1 and len(running(started)) == 1       # open exactly inside the block

    run(scenario())
    assert running(started) == []


def test_the_microphone_process_ends_when_the_listener_fails_in_the_middle_of_listening(door, monkeypatch):
    started = install_stand_in_ffmpeg(monkeypatch, ENDLESS_STREAM)
    install_recognition(monkeypatch)

    async def scenario():
        async with PortalChannel().listen("Portal") as door_listening:
            assert len(running(started)) == 1
            await door_listening.next_utterance(0.2)
            raise ValueError("the conversation broke off")

    with pytest.raises(ValueError, match="broke off"):
        run(scenario())
    assert len(started) == 1 and running(started) == []


def test_the_microphone_process_ends_when_the_listening_is_cancelled(door, monkeypatch):
    started = install_stand_in_ffmpeg(monkeypatch, ENDLESS_STREAM)

    async def scenario():
        async def listen_for_ever():
            async with PortalChannel().listen("Portal") as door_listening:
                await door_listening.next_utterance(None)

        task = asyncio.create_task(listen_for_ever())
        while not started or not running(started):
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(scenario())
    assert len(started) == 1 and running(started) == []


def test_the_microphone_process_ends_when_opening_is_cancelled_before_the_first_sound(door, monkeypatch):
    started = install_stand_in_ffmpeg(monkeypatch, "time.sleep(60)")       # a stream that never delivers

    async def scenario():
        task = asyncio.create_task(PortalChannel().listen("Portal").open())
        while not started:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(scenario())
    assert running(started) == []


def test_the_microphone_process_ends_when_the_first_sound_does_not_come(door, monkeypatch):
    started = install_stand_in_ffmpeg(monkeypatch, "sys.stderr.write('401 Unauthorized\\n')\nsys.exit(1)")

    async def scenario():
        async with PortalChannel().listen("Portal"):
            pytest.fail("the block must not be entered")

    with pytest.raises(RuntimeError, match="401 Unauthorized"):
        run(scenario())
    assert running(started) == []


# ---- sending from the first sentence on: the real sending in real time, on a recording session -----------------------


def tone(seconds: float, amplitude: int = 8000) -> bytes:
    """``seconds`` of a 440 Hz tone as the TTS service's PCM (48 kHz, 16-bit, mono), a piece of speech that is never silence."""
    count = round(seconds * 48000)
    return struct.pack(f"<{count}h", *(int(amplitude * math.sin(2 * math.pi * 440 * index / 48000)) for index in range(count)))


class ControlledSpeech:
    """The TTS service's speech as the test lets it come: ``start_speech_stream`` answers when ``release`` is set (the
    first piece is in ``buffer`` by then, as the real one answers when its first segment is converted), the rest is appended
    by the test, the end is ``buffer.close()``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.buffer = TTSBuffer(growing=True)
        self.release = asyncio.Event()
        self.asked = 0

        async def start(parts, paragraph_pause_ms, language, label, session_id=None):
            self.asked += 1
            await self.release.wait()
            return self.buffer

        monkeypatch.setattr(speech, "start_speech_stream", start)


async def until(condition: Callable[[], object], seconds: float = 5.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the condition did not come true"
        await asyncio.sleep(0.01)


def started_ffmpegs(monkeypatch: pytest.MonkeyPatch) -> list[asyncio.subprocess.Process]:
    """Every process the speech starts (its ffmpeg), to see which of them still run."""
    started: list[asyncio.subprocess.Process] = []
    real = asyncio.create_subprocess_exec

    async def recording(*argv, **options):
        process = await real(*argv, **options)
        started.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", recording)
    return started


@pytest.fixture
def camera(door, monkeypatch) -> list[FakeSession]:
    """The real sending (``backchannel.speak``, in real time) on a recording session instead of the camera, with short silence
    around the speech; the sessions it opens."""
    monkeypatch.setattr(portal_channel, "speak", backchannel.speak)
    use_setting(monkeypatch, config.LEAD_SILENCE_MS, 100)
    use_setting(monkeypatch, config.TAIL_SILENCE_MS, 100)
    return install_session(monkeypatch)


def test_the_backchannel_opens_with_the_first_piece_and_sends_while_the_rest_is_still_made(camera, monkeypatch):
    controlled = ControlledSpeech(monkeypatch)
    ffmpegs = started_ffmpegs(monkeypatch)
    channel = PortalChannel()

    async def scenario():
        task = asyncio.create_task(channel.send_reply(reply(), system_turn()))
        await asyncio.sleep(0.4)
        assert controlled.asked == 1 and camera == [] and "Portal" not in channel._speaking     # no piece yet: the camera is not called
        controlled.buffer.append(tone(0.3))
        controlled.release.set()
        await until(lambda: camera and camera[0].speech_packets >= 5)
        assert not task.done() and not controlled.buffer.done and camera[0].events == ["connect", "open"]   # the speech is not complete
        assert channel._speaking["Portal"].until == math.inf       # the door is deaf, and nobody knows for how long
        controlled.buffer.append(tone(0.3))
        controlled.buffer.close()
        await task

    run(asyncio.wait_for(scenario(), 20))
    assert len(camera) == 1 and camera[0].events == ["connect", "open", "teardown", "close"]
    assert 29 <= camera[0].speech_packets <= 31                    # 0.6 s of speech in 20 ms packets
    assert channel._speaking["Portal"].until != math.inf and [p.returncode for p in ffmpegs] == [0]


def test_a_piece_that_is_late_is_bridged_with_silence_in_the_beat_and_the_gap_is_logged(camera, monkeypatch):
    controlled = ControlledSpeech(monkeypatch)
    spoken: list[backchannel.Spoken] = []

    def recording_speak(*arguments):
        spoken.append(backchannel.speak(*arguments))
        return spoken[-1]

    monkeypatch.setattr(portal_channel, "speak", recording_speak)
    channel = PortalChannel()
    lines: list[str] = []
    monkeypatch.setattr(channel, "channel_log", lambda message, level="info": lines.append(message))

    async def scenario():
        task = asyncio.create_task(channel.send_reply(reply(), system_turn()))
        controlled.buffer.append(tone(0.2))
        controlled.release.set()
        await asyncio.sleep(0.8)                                   # the second sentence takes its time
        controlled.buffer.append(tone(0.2))
        controlled.buffer.close()
        await task

    run(asyncio.wait_for(scenario(), 20))
    session = camera[0]
    sounding = [number for number, payload in enumerate(session.payloads) if payload != SILENT_PAYLOAD]
    assert 19 <= len(sounding) <= 21
    between = sounding[-1] - sounding[0] + 1 - len(sounding)       # the silent packets between the first and the last sound
    assert between >= 15 and spoken[0].sent.bridged_s >= between * 0.02 - 0.05
    (line,) = lines                                                # what the log says of this announcement
    assert "said at the door" in line and re.search(r"first sound at the door \d\.\d\d s after the request", line)
    assert f"bridged with silence {spoken[0].sent.bridged_s:.2f} s" in line and "backchannel opened in" in line
    assert session.sequences == [(session.sequences[0] + number) % 65536 for number in range(len(session.sequences))]


def test_the_volume_of_the_door_is_applied_to_every_piece(door, monkeypatch):
    save_doors({**FRONT_DOOR, "volume": 50, "password": ""})
    controlled = ControlledSpeech(monkeypatch)

    async def scenario():
        task = asyncio.create_task(PortalChannel().send_reply(reply(), system_turn()))
        controlled.buffer.append(tone(0.3))
        controlled.release.set()
        await asyncio.sleep(0.3)
        controlled.buffer.append(tone(0.3))
        controlled.buffer.close()
        await task

    run(asyncio.wait_for(scenario(), 20))
    (_, samples), = door.said
    lead = int(LEAD_SILENCE_S * backchannel.SEND_RATE)
    first, second = samples[lead + 400:lead + 2000], samples[lead + 2800:lead + 4400]      # inside each piece, away from the seam
    assert 3900 <= max(first) <= 4010 and 3900 <= max(second) <= 4010        # 8000 at 50 %, the second piece as well


def test_a_cancelled_announcement_stops_the_sending_the_conversion_and_the_speech(camera, monkeypatch):
    controlled = ControlledSpeech(monkeypatch)
    ffmpegs = started_ffmpegs(monkeypatch)
    channel = PortalChannel()

    async def scenario():
        producer = asyncio.create_task(asyncio.sleep(60))         # what makes the rest of the speech
        controlled.buffer.producer = producer
        controlled.buffer.append(tone(3.0))                       # more than the test waits for: the stream would not end by itself
        controlled.release.set()
        task = asyncio.create_task(channel.send_reply(reply(), system_turn()))
        await until(lambda: camera and camera[0].speech_packets >= 5)
        assert [p.returncode for p in ffmpegs] == [None]
        cancelled_at = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        stopped_at = time.monotonic()
        count = len(camera[0].recorder.sent)
        await asyncio.sleep(0.3)
        assert len(camera[0].recorder.sent) == count < 100      # the thread sends nothing any more (3 s are 150 packets)
        assert camera[0].events == ["connect", "open", "teardown", "close"]
        assert len(ffmpegs) == 1 and ffmpegs[0].returncode is not None      # ffmpeg is ended
        assert producer.cancelled()                              # the speech that is still being made is dropped
        marker = channel._speaking["Portal"]
        assert cancelled_at + ECHO_TAIL_S <= marker.until <= stopped_at + ECHO_TAIL_S + 0.01
        assert stopped_at - cancelled_at < 0.5

    run(asyncio.wait_for(scenario(), 20))


def test_a_recording_is_sent_through_the_same_stream_in_real_time(camera, tmp_path):
    run(PortalChannel().play_recording("Portal", recording(tmp_path / "a.wav"), "test"))
    assert camera[0].events == ["connect", "open", "teardown", "close"] and 49 <= camera[0].speech_packets <= 51


def test_the_pieces_of_the_speech_are_converted_continuously_without_a_seam(door, monkeypatch):
    controlled = ControlledSpeech(monkeypatch)
    cuts = [2 * 6001, 2 * 20555]                                   # TTS pieces of any length, not of whole milliseconds
    pcm = ONE_SECOND_OF_SPEECH

    async def scenario() -> list[list[int]]:
        controlled.buffer.append(pcm[:cuts[0]])
        controlled.release.set()
        generator = speech.spoken_samples(reply(), "test")
        got = [await anext(generator)]                              # the first piece is converted before the others are there
        assert not controlled.buffer.done
        controlled.buffer.append(pcm[cuts[0]:cuts[1]])
        await asyncio.sleep(0.1)
        controlled.buffer.append(pcm[cuts[1]:])
        controlled.buffer.close()
        got += [piece async for piece in generator]
        return got

    pieces = run(asyncio.wait_for(scenario(), 20))
    whole = backchannel.ffmpeg_samples(["-f", "s16le", "-ar", "48000", "-ac", "1", "-i", "pipe:0"], pcm)
    assert len(pieces) > 1 and [sample for piece in pieces for sample in piece] == whole
