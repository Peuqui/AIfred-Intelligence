"""The door audio test of Vigilantia (scripts/door_audio_test.py) without a camera: the G.711 encoding, the tracks
of the camera's SDP and the measurement of the delay until the microphone hears a beep."""

import math
import struct
import warnings

from aifred.plugins.tools.vigilantia.scripts import door_audio_test as door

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
    assert bytes(door.mulaw(sample) for sample in samples) == expected


def test_the_backchannel_is_the_sendonly_audio_track() -> None:
    tracks = door.tracks_of(SDP)
    assert [(track.media, track.direction, track.control) for track in tracks] == [
        ("video", "recvonly", "track1"), ("audio", "recvonly", "track2"), ("audio", "sendonly", "track3"),
    ]
    assert tracks[2].codec == "PCMU/8000"


def test_a_beep_in_the_microphone_gives_the_delay_of_the_loop() -> None:
    rate, piece = door.MIC_RATE, door.MIC_CHUNK // 2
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
    rate, piece = door.MIC_RATE, door.MIC_CHUNK // 2
    samples = [int(30 * math.sin(index * 0.37)) for index in range(4 * rate)]
    mic = struct.pack(f"<{len(samples)}h", *samples)
    arrivals = [(number + 1) * piece / rate for number in range(len(samples) // piece)]
    heard, _ = door.heard_beeps(mic, arrivals, [1.5])
    assert heard[0].delay_s is None
