"""The Portal channel's backchannel (backchannel.py) and the door audio test (scripts/door_audio_test.py) without a
camera: the G.711 encoding, the tracks of the camera's SDP, the RTP packets and the sessions of an announcement, and the
measurement of the delay until the microphone hears a beep."""

import math
import socket
import struct
import warnings
from typing import TYPE_CHECKING

import pytest

from aifred.plugins.channels.portal_channel import backchannel, config
from aifred.plugins.channels.portal_channel.scripts import door_audio_test as door

if TYPE_CHECKING:
    _SessionBase = backchannel.RtspSession
else:
    _SessionBase = object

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


def test_a_beep_in_the_microphone_gives_the_delay_of_the_loop() -> None:
    rate, piece = config.MIC_RATE, config.MIC_CHUNK_BYTES // 2
    sent_at, sound_at, stream_lag = 2.0, 2.4, 0.3      # beep sent at 2.0 s, in the samples at 2.4 s, stream 0.3 s late
    samples = [int(30 * math.sin(index * 0.37)) for index in range(4 * rate)]           # a quiet background
    start = int(sound_at * rate)
    for index in range(int(door.BEEP_SECONDS * rate)):
        samples[start + index] += int(8000 * math.sin(2 * math.pi * door.BEEP_HZ * index / rate))
    mic = struct.pack(f"<{len(samples)}h", *samples)
    arrivals = [(number + 1) * piece / rate + stream_lag for number in range(len(samples) // piece)]

    heard, floor = door.heard_beeps(mic, arrivals, [sent_at])
    assert heard[0].delay_s is not None and abs(heard[0].delay_s - (sound_at + stream_lag - sent_at)) < 0.03
    assert heard[0].level_db > floor + 40


def test_a_beep_the_microphone_never_hears_is_reported_as_such() -> None:
    rate, piece = config.MIC_RATE, config.MIC_CHUNK_BYTES // 2
    samples = [int(30 * math.sin(index * 0.37)) for index in range(4 * rate)]
    mic = struct.pack(f"<{len(samples)}h", *samples)
    arrivals = [(number + 1) * piece / rate for number in range(len(samples) // piece)]
    heard, _ = door.heard_beeps(mic, arrivals, [1.5])
    assert heard[0].delay_s is None


# ---- sending ----------------------------------------------------------------------------------------------------


class RecordingSocket(socket.socket):
    """A socket that sends nowhere: it keeps what is written and never has anything to read."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[bytes] = []

    def sendall(self, data: bytes, flags: int = 0) -> None:    # type: ignore[override]
        self.sent.append(bytes(data))

    def recv(self, bufsize: int, flags: int = 0) -> bytes:
        raise TimeoutError

    def settimeout(self, value: float | None) -> None:
        pass


class FakeSession(_SessionBase):
    """The RTSP session of the camera, without a camera: it records how an announcement uses it."""

    opened: list["FakeSession"] = []

    def __init__(self, cam: backchannel.Camera) -> None:
        self.cam = cam
        self.recorder = RecordingSocket()
        self.sock = self.recorder
        self.events: list[str] = ["connect"]
        FakeSession.opened.append(self)

    def open_backchannel(self) -> None:
        self.events.append("open")

    def teardown(self) -> None:
        self.events.append("teardown")

    def close(self) -> None:
        self.events.append("close")
        self.recorder.close()


CAMERA = backchannel.Camera("camera.test", 554, "user", "secret", "main", "sub")


def test_the_samples_go_out_as_interleaved_rtp_packets_of_20_ms() -> None:
    session = FakeSession(CAMERA)
    samples = [100, -100] * 200 + [5]                      # 401 samples: three packets, the last one padded
    backchannel.send(session, samples)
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
    FakeSession.opened.clear()
    monkeypatch.setattr(backchannel, "RtspSession", FakeSession)
    first = backchannel.speak(CAMERA, [0] * 160)
    backchannel.speak(CAMERA, [0] * 160)
    assert [session.events for session in FakeSession.opened] == [["connect", "open", "teardown", "close"]] * 2
    assert len(FakeSession.opened[0].recorder.sent) == 1 and first.sent_s >= 0 and first.open_s >= 0


def test_a_session_is_closed_when_the_camera_offers_no_backchannel(monkeypatch: pytest.MonkeyPatch) -> None:
    class NoBackchannel(FakeSession):
        def open_backchannel(self) -> None:
            raise backchannel.BackchannelError("no backchannel")

    FakeSession.opened.clear()
    monkeypatch.setattr(backchannel, "RtspSession", NoBackchannel)
    with pytest.raises(backchannel.BackchannelError):
        backchannel.speak(CAMERA, [0] * 160)
    assert FakeSession.opened[0].events == ["connect", "close"] and FakeSession.opened[0].recorder.sent == []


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
