"""The Portal channel's backchannel (backchannel.py) and the door audio test (scripts/door_audio_test.py) without a
camera: the G.711 encoding, the tracks of the camera's SDP, the RTP packets and the sessions of an announcement, and the
measurement of the delay until the microphone hears a sound."""

import math
import socket
import struct
import threading
import time
import warnings

import pytest
from fake_portal_session import SILENT_PAYLOAD, FakeSession, install_session

from aifred.plugins.channels.portal_channel import backchannel, config
from aifred.plugins.channels.portal_channel.scripts import door_audio_test as door

# What the TrackMix answered to DESCRIBE with the backchannel header (05.12.2026), shortened.
SDP = """v=0
o=- 1 1 IN IP4 192.168.0.251
s=Session streamed by "preview"
t=0 0
m=video 0 RTP/AVP 96
a=rtpmap:96 H265/90000
a=recvonly
a=control:track1
m=audio 0 RTP/AVP 97
a=rtpmap:97 MPEG4-GENERIC/16000
a=recvonly
a=control:track2
m=audio 0 RTP/AVP 0
a=rtpmap:0 PCMU/8000
a=sendonly
a=control:track3
"""


def test_mulaw_is_g711_as_the_standard_library_encodes_it() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        import audioop

    samples = [-32768, -32635, -20000, -1000, -100, -1, 0, 1, 100, 1000, 20000, 32635, 32767]
    samples += list(range(-32768, 32768, 997))
    expected = audioop.lin2ulaw(struct.pack(f"<{len(samples)}h", *samples), 2)
    assert bytes(backchannel.mulaw(sample) for sample in samples) == expected


def test_the_backchannel_is_the_sendonly_audio_track() -> None:
    tracks = backchannel.tracks_of(SDP)
    assert [(track.media, track.direction, track.control) for track in tracks] == [
        ("video", "recvonly", "track1"), ("audio", "recvonly", "track2"), ("audio", "sendonly", "track3"),
    ]
    assert tracks[2].codec == "PCMU/8000"


def test_a_sound_in_the_microphone_gives_the_delay_of_the_loop() -> None:
    rate, piece = config.MIC_RATE, config.MIC_CHUNK_BYTES // 2
    sent_at, sound_at, stream_lag = 2.0, 2.4, 0.3      # sound sent at 2.0 s, in the samples at 2.4 s, stream 0.3 s late
    samples = [int(30 * math.sin(index * 0.37)) for index in range(4 * rate)]           # a quiet background
    start = int(sound_at * rate)
    for index in range(int(0.25 * rate)):
        samples[start + index] += int(8000 * math.sin(2 * math.pi * 600.0 * index / rate))
    mic = struct.pack(f"<{len(samples)}h", *samples)
    arrivals = [(number + 1) * piece / rate + stream_lag for number in range(len(samples) // piece)]

    heard = door.heard_sounds(mic, arrivals, [door.Mark("pong", 600.0, sent_at)])
    assert heard[0].delay_s is not None and abs(heard[0].delay_s - (sound_at + stream_lag - sent_at)) < 0.03
    assert heard[0].level_db > heard[0].floor_db + 40


def test_a_sound_is_looked_for_at_its_own_frequency_only() -> None:
    """A 600 Hz tone in the microphone is the pong, not the ping (1000 Hz)."""
    rate, piece = config.MIC_RATE, config.MIC_CHUNK_BYTES // 2
    samples = [int(30 * math.sin(index * 0.37)) for index in range(4 * rate)]
    for index in range(int(0.25 * rate)):
        samples[int(2.0 * rate) + index] += int(8000 * math.sin(2 * math.pi * 600.0 * index / rate))
    mic = struct.pack(f"<{len(samples)}h", *samples)
    arrivals = [(number + 1) * piece / rate for number in range(len(samples) // piece)]
    heard = door.heard_sounds(mic, arrivals, [door.Mark("ping", 1000.0, 1.5), door.Mark("pong", 600.0, 1.5)])
    assert heard[0].delay_s is None
    assert heard[1].delay_s is not None


def test_a_sound_the_microphone_never_hears_is_reported_as_such() -> None:
    rate, piece = config.MIC_RATE, config.MIC_CHUNK_BYTES // 2
    samples = [int(30 * math.sin(index * 0.37)) for index in range(4 * rate)]
    mic = struct.pack(f"<{len(samples)}h", *samples)
    arrivals = [(number + 1) * piece / rate for number in range(len(samples) // piece)]
    heard = door.heard_sounds(mic, arrivals, [door.Mark("ping", 1000.0, 1.5)])
    assert heard[0].delay_s is None


def test_the_test_plays_the_sounds_of_the_pucks_each_found_at_its_strongest_frequency() -> None:
    show = door.programme("")
    assert [mark.name for mark in show.marks] == ["ping", "pong", "Ding-Dong", "Dong-Ding"]
    hz = {mark.name: mark.hz for mark in show.marks}
    assert abs(hz["ping"] - 1000) < 5 and abs(hz["pong"] - 600) < 5
    assert all(0 < value < backchannel.SEND_RATE / 2 for value in hz.values())
    starts = [round(mark.at * backchannel.SEND_RATE) for mark in show.marks]
    assert starts == sorted(starts) and starts[0] == len(backchannel.silence(config.setting_seconds(config.LEAD_SILENCE_MS)))
    ping = door.sound("ping.wav").samples
    assert show.samples[starts[0]:starts[0] + len(ping)] == ping


# ---- sending ----------------------------------------------------------------------------------------------------


CAMERA = backchannel.Camera("camera.test", 554, "user", "secret", "main", "sub")
CONNECT_TIMEOUT_S = 10.0     # what the tests wait for the camera's answers (the form's default)


def sent(session: FakeSession, source: backchannel.SampleStream, stop: threading.Event | None = None) -> backchannel.Sent:
    return backchannel.send(session, source, stop or threading.Event())


def test_the_samples_go_out_as_interleaved_rtp_packets_of_20_ms() -> None:
    session = FakeSession(CAMERA, CONNECT_TIMEOUT_S)
    samples = [100, -100] * 200 + [5]                      # 401 samples: three packets, the last one padded
    sent(session, backchannel.SampleStream.complete(samples))
    packets = session.recorder.sent
    assert len(packets) == 3
    for number, framed in enumerate(packets):
        assert framed[:2] == b"$\x00" and struct.unpack(">H", framed[2:4])[0] == len(framed) - 4
        marker_and_type, sequence = framed[5], struct.unpack(">H", framed[6:8])[0]
        assert framed[4] == 0x80 and marker_and_type == (0x80 if number == 0 else 0)    # RTP version 2, PCMU, marker on the first
        assert len(framed) == 4 + 12 + backchannel.PACKET_SAMPLES
        assert sequence == (struct.unpack(">H", packets[0][6:8])[0] + number) % 65536
    assert packets[0][16:] == bytes(backchannel.mulaw(sample) for sample in samples[:160])
    assert packets[2][16:] == bytes(backchannel.mulaw(sample) for sample in [*samples[320:], *[0] * 79])


def test_every_announcement_opens_its_own_session_and_ends_it(monkeypatch: pytest.MonkeyPatch) -> None:
    sessions = install_session(monkeypatch)
    first = backchannel.speak(CAMERA, backchannel.SampleStream.complete([0] * 160), threading.Event(), CONNECT_TIMEOUT_S)
    backchannel.speak(CAMERA, backchannel.SampleStream.complete([0] * 160), threading.Event(), CONNECT_TIMEOUT_S)
    assert [session.events for session in sessions] == [["connect", "open", "teardown", "close"]] * 2
    assert len(sessions[0].recorder.sent) == 1 and first.sent.sent_s >= 0 and first.open_s >= 0 and not first.sent.stopped


def test_an_announcement_gives_its_session_the_time_limit_it_was_told(monkeypatch: pytest.MonkeyPatch) -> None:
    sessions = install_session(monkeypatch)
    backchannel.speak(CAMERA, backchannel.SampleStream.complete([0] * 160), threading.Event(), 7.5)
    assert [session.connect_timeout_s for session in sessions] == [7.5]


def test_the_connection_to_the_camera_waits_as_long_as_it_was_told(monkeypatch: pytest.MonkeyPatch) -> None:
    waited: list[float | None] = []

    def refuse(address: tuple[str, int], timeout: float | None = None) -> socket.socket:
        waited.append(timeout)
        raise ConnectionRefusedError("camera.test:554")

    monkeypatch.setattr(backchannel.socket, "create_connection", refuse)
    with pytest.raises(ConnectionRefusedError):
        backchannel.RtspSession(CAMERA, 3.5)
    assert waited == [3.5]


def test_a_session_is_closed_when_the_camera_offers_no_backchannel(monkeypatch: pytest.MonkeyPatch) -> None:
    class NoBackchannel(FakeSession):
        def open_backchannel(self) -> None:
            raise backchannel.BackchannelError("no backchannel")

    sessions = install_session(monkeypatch)
    monkeypatch.setattr(backchannel, "RtspSession", NoBackchannel)
    with pytest.raises(backchannel.BackchannelError):
        backchannel.speak(CAMERA, backchannel.SampleStream.complete([0] * 160), threading.Event(), CONNECT_TIMEOUT_S)
    assert sessions[0].events == ["connect", "close"] and sessions[0].recorder.sent == []


def test_a_session_without_backchannel_track_says_what_the_camera_offers() -> None:
    class Described(backchannel.RtspSession):
        def __init__(self) -> None:         # no connection: only describe() is replaced
            pass

        def describe(self) -> tuple[str, list[backchannel.Track]]:
            return "rtsp://x/", [backchannel.Track("video", "H265/90000", "recvonly", "track1")]

    with pytest.raises(backchannel.BackchannelError, match="video H265/90000 recvonly"):
        Described().open_backchannel()


# ---- ffmpeg -----------------------------------------------------------------------------------------------------


def test_ffmpeg_makes_8_khz_samples_of_what_it_reads() -> None:
    one_second = struct.pack("<48000h", *(int(8000 * math.sin(2 * math.pi * 440 * index / 48000)) for index in range(48000)))
    samples = backchannel.ffmpeg_samples(["-f", "s16le", "-ar", "48000", "-ac", "1", "-i", "pipe:0"], one_second)
    assert abs(len(samples) - backchannel.SEND_RATE) <= 8 and max(samples) > 6000


def test_a_failing_ffmpeg_raises_with_its_message() -> None:
    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        backchannel.ffmpeg_samples(["-i", "/nonexistent/file.mp3"])


# ---- the stream: filled while it is sent ------------------------------------------------------------------------


def test_a_stream_has_its_lead_silence_in_front_its_tail_behind_and_the_volume_on_every_piece() -> None:
    stream = backchannel.SampleStream(lead_s=0.02, volume=0.5)           # 160 samples of lead
    stream.put([1000] * 160)
    stream.put([-400] * 160)                                              # a second piece is scaled as well
    stream.close(tail_s=0.01)                                             # 80 samples of tail
    assert stream.speech_from == 160
    taken = []
    while (packet := stream.next_packet()) is not None:
        assert packet[1] is False                                         # everything is there: no gap
        taken += packet[0]
    assert taken[:160] == [0] * 160 and taken[160:320] == [500] * 160 and taken[320:480] == [-200] * 160
    assert taken[480:] == [0] * 160                                       # the tail, padded to a whole packet


def test_a_packet_that_is_not_made_yet_is_a_gap_and_takes_nothing() -> None:
    stream = backchannel.SampleStream()
    stream.put([7] * 100)                                                 # less than a packet: not sent half, silence instead
    assert stream.next_packet() == ([0] * 160, True)
    stream.put([8] * 60)
    assert stream.next_packet() == ([7] * 100 + [8] * 60, False)
    assert stream.next_packet() == ([0] * 160, True)
    stream.close()
    assert stream.next_packet() is None


def test_a_late_piece_is_bridged_with_silence_in_the_beat_and_the_speech_goes_on_where_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    sessions = install_session(monkeypatch)
    stream = backchannel.SampleStream()
    first, second = [1000 + number for number in range(160)], [2000 + number for number in range(160)]
    stream.put(first)

    def late_piece() -> None:
        time.sleep(0.3)                                                   # 15 packets with nothing to send
        stream.put(second)
        stream.close()

    threading.Thread(target=late_piece).start()
    spoken = backchannel.speak(CAMERA, stream, threading.Event(), CONNECT_TIMEOUT_S)
    session = sessions[0]
    payloads = session.payloads
    speech = [payload for payload in payloads if payload != SILENT_PAYLOAD]
    assert speech == [bytes(backchannel.mulaw(sample) for sample in piece) for piece in (first, second)]
    assert payloads[0] == speech[0] and payloads[-1] == speech[1] and len(payloads) >= 12      # the gap between them
    assert session.sequences == [(session.sequences[0] + number) % 65536 for number in range(len(payloads))]   # no gap in RTP
    assert spoken.sent.bridged_s == pytest.approx((len(payloads) - 2) * 0.02) and spoken.sent.bridged_s >= 0.25


def test_the_first_packet_with_speech_is_told_apart_from_the_lead_silence(monkeypatch: pytest.MonkeyPatch) -> None:
    install_session(monkeypatch)
    stream = backchannel.SampleStream(lead_s=0.1)                         # five packets of silence first
    stream.put([1000] * 160)
    stream.close()
    spoken = backchannel.speak(CAMERA, stream, threading.Event(), CONNECT_TIMEOUT_S)
    assert spoken.sent.first_speech is not None and spoken.sent.first_speech - spoken.sent.started == pytest.approx(0.1, abs=0.03)
    assert spoken.sent.bridged_s == 0.0


def test_stop_ends_the_sending_at_once_and_the_session_with_a_teardown(monkeypatch: pytest.MonkeyPatch) -> None:
    sessions = install_session(monkeypatch)
    stream = backchannel.SampleStream()
    stream.put([1000] * 160 * 50)                                         # a second of speech and the stream stays open
    stop = threading.Event()
    results: list[backchannel.Spoken] = []
    thread = threading.Thread(target=lambda: results.append(backchannel.speak(CAMERA, stream, stop, CONNECT_TIMEOUT_S)))
    thread.start()
    time.sleep(0.2)
    stop.set()
    stopped_at = time.monotonic()
    thread.join(5)
    assert not thread.is_alive() and time.monotonic() - stopped_at < 0.1        # the packet it was waiting for, not the stream's end
    assert sessions[0].events == ["connect", "open", "teardown", "close"] and results[0].sent.stopped
    count = len(sessions[0].recorder.sent)
    time.sleep(0.1)
    assert len(sessions[0].recorder.sent) == count < 20
