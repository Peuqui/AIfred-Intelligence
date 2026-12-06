#!/usr/bin/env python3
"""Audio test of the camera at the door: does its speaker play what AIfred sends, how long does it take, and how loud
does its own microphone hear it again (echo)?

The camera offers its speaker as the ONVIF backchannel of its RTSP server (``backchannel.py``: a third track, G.711
µ-law 8 kHz, ``sendonly``, only when DESCRIBE carries ``Require: www.onvif.org/ver20/backchannel``); its microphone is
the AAC track of every stream (report ``data/research/reolink_zwei_wege_audio_2026-11-30.md``). The camera is a door of
the Portal channel's table (``--door NAME``; without it the only door, with several doors an error that lists their
names); ``--host``, ``--port``, ``--user``, ``--password``, ``--speaker-path`` and ``--mic-path`` replace single values
for this run (a password on the command line is visible in the process list of this machine). Without any door in the
table the camera is the defaults plus these values.

Modes::

    # What the camera offers, nothing played, nothing recorded
    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.channels.portal_channel.scripts.door_audio_test probe

    # Only build what would be sent (the sounds and the sentence) as sent.wav, nothing played
    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.channels.portal_channel.scripts.door_audio_test prepare

    # Only the microphone, N seconds
    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.channels.portal_channel.scripts.door_audio_test listen --seconds 10

    # Speaker test: the sounds (ping, pong, Ding-Dong, Dong-Ding) and a spoken sentence while the microphone records, then
    # the evaluation
    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.channels.portal_channel.scripts.door_audio_test play

    # Listening as the channel does it: every utterance at the door as text, with the times (end of the speech
    # recognised -> text); --say lets the door speak first (the echo must not become an utterance)
    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.channels.portal_channel.scripts.door_audio_test hear --seconds 30 --say "Hallo, hier ist AIfred."

``play`` sounds at the door, ``listen`` and ``hear`` record it (``hear`` and ``--say`` also speak there): all of them only with
Peuqui there (his decision, 02.12.2026). ``hear`` works through the door of the table, as the channel does (no
``--host`` and the like). The microphone's ffmpeg gets the camera's login in its URL (visible in the process list of this
machine while it runs). What ``play`` and ``listen`` record lies in ``.agent-orc/previews/door-test-<time>/`` (sent.wav,
mic.wav, report.txt).

The sounds are the ones of the pucks (``sounds/`` of the plugin, copied from FreeEchoDot2 ``audio_samples/``, Peuqui
06.12.2026: they sound good, a synthetic beep does not). Each one is found in the microphone at its own strongest
frequency, read from the file (ping 1000 Hz, pong 600 Hz).
"""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import struct
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[5]  # aifred/plugins/channels/<plugin>/scripts/<script>.py
sys.path.insert(0, str(REPO_ROOT))
# A helper, not the app: without CLI mode the first log line of an imported aifred resets the service's live debug log.
os.environ.setdefault("AIFRED_CLI_MODE", "1")

from aifred.lib.envelope import InboundMessage, OutboundMessage, ReplyPart
from aifred.plugins.channels.portal_channel import PortalChannel
from aifred.plugins.channels.portal_channel.backchannel import (
    SEND_RATE,
    BackchannelError,
    Camera,
    RtspSession,
    SampleStream,
    ffmpeg_samples,
    silence,
    speak,
)
from aifred.plugins.channels.portal_channel.config import (
    CONNECT_TIMEOUT_S,
    DEFAULT_MIC_STREAM,
    DEFAULT_PORT,
    DEFAULT_SPEAKER_STREAM,
    LEAD_SILENCE_MS,
    MIC_CHUNK_BYTES,
    MIC_RATE,
    MIC_TIMEOUT_S,
    TAIL_SILENCE_MS,
    setting_seconds,
)
from aifred.plugins.channels.portal_channel.doors import door, door_names
from aifred.plugins.channels.portal_channel.microphone import Microphone, Piece

SOUND_FOLDER = Path(__file__).resolve().parents[1] / "sounds"
SOUNDS = ("ping.wav", "pong.wav", "Ding-Dong.wav", "Dong-Ding.wav")
SOUND_GAP_SECONDS = 0.75   # silence after each sound, so that its echo is over before the next one starts
SENTENCE = "Hallo, hier spricht AIfred. Das ist ein Test der Türkamera."
OUT_ROOT = REPO_ROOT / ".agent-orc" / "previews"


# ---- audio ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sound:
    """A sound of ``SOUND_FOLDER`` as the speaker gets it, and the frequency it is found at in the microphone."""

    name: str
    samples: list[int]
    hz: float


def strongest_hz(samples: list[int], rate: int) -> float:
    spectrum = np.abs(np.fft.rfft(np.asarray(samples, dtype=np.float64)))
    return float(np.fft.rfftfreq(len(samples), 1 / rate)[int(np.argmax(spectrum))])


def sound(name: str) -> Sound:
    samples = ffmpeg_samples(["-i", str(SOUND_FOLDER / name)])
    return Sound(name.removesuffix(".wav"), samples, strongest_hz(samples, SEND_RATE))


async def _spoken_segments(text: str) -> list[tuple[str, bytes]]:
    """The sentence in AIfred's voice through the TTS service: media type and audio of each segment."""
    from aifred.lib.speech_synthesis import open_reading

    stream = await open_reading(text, language="de", agent="aifred", paragraph_pause_ms=0)
    return [(segment.media_type, segment.audio) async for segment in stream if segment.audio]


def spoken(text: str) -> list[int]:
    """The sentence as 8 kHz samples."""
    samples: list[int] = []
    for media_type, audio in asyncio.run(_spoken_segments(text)):
        suffix = "." + media_type.rsplit("/", 1)[-1].replace("mpeg", "mp3")
        with tempfile.NamedTemporaryFile(suffix=suffix) as file:
            file.write(audio)
            file.flush()
            samples += ffmpeg_samples(["-i", file.name])
    return samples


@dataclass(frozen=True)
class Mark:
    """Where a sound starts in what is sent (seconds from the first sample), or in the time of this machine."""

    name: str
    hz: float
    at: float


@dataclass
class Programme:
    """What goes to the speaker, and where each sound starts in it."""

    samples: list[int] = field(default_factory=list)
    marks: list[Mark] = field(default_factory=list)

    def add(self, samples: list[int]) -> None:
        self.samples += samples

    def add_sound(self, played: Sound) -> None:
        self.marks.append(Mark(played.name, played.hz, len(self.samples) / SEND_RATE))
        self.samples += played.samples


def programme(text: str) -> Programme:
    show = Programme()
    show.add(silence(setting_seconds(LEAD_SILENCE_MS)))
    for name in SOUNDS:
        show.add_sound(sound(name))
        show.add(silence(SOUND_GAP_SECONDS))
    show.add(silence(0.5))
    if text:
        show.add(spoken(text))
    show.add(silence(setting_seconds(TAIL_SILENCE_MS)))
    return show


# ---- the microphone ---------------------------------------------------------------------------------------------


class Recorder:
    """Keeps every piece the microphone delivers (the microphone's thread appends, the main thread reads after the close)."""

    def __init__(self, cam: Camera) -> None:
        self.pieces: list[Piece] = []
        self.microphone = Microphone(cam, self.pieces.append)

    def wait_for_sound(self, seconds: float) -> None:
        try:
            self.microphone.wait_for_first_piece(seconds)
        except RuntimeError as error:
            self.microphone.close()
            raise SystemExit(str(error)) from error

    def stop(self) -> tuple[bytes, list[float]]:
        """All samples and, per sample offset of each piece, when it arrived."""
        self.microphone.close()
        return b"".join(piece.pcm for piece in self.pieces), [piece.arrived for piece in self.pieces]


def tone_level(samples: list[int], start: int, length: int, rate: int, hz: float) -> float:
    """The level of ``hz`` in a window (Goertzel), as amplitude of full scale."""
    coefficient = 2 * math.cos(2 * math.pi * hz / rate)
    previous = before = 0.0
    for sample in samples[start:start + length]:
        previous, before = sample / 32768 + coefficient * previous - before, previous
    power = previous * previous + before * before - coefficient * previous * before
    return math.sqrt(max(power, 0.0)) * 2 / length


def db(value: float) -> float:
    return 20 * math.log10(max(value, 1e-9))


@dataclass
class Heard:
    mark: Mark
    delay_s: float | None
    level_db: float
    floor_db: float


def heard_sounds(mic: bytes, arrivals: list[float], marks: list[Mark]) -> list[Heard]:
    """Per sound (``marks`` in the time of this machine) the delay until the microphone's stream carried it, its level,
    and the background at its frequency before the first sound."""
    samples = list(struct.unpack(f"<{len(mic) // 2}h", mic))
    window = MIC_RATE // 100                       # 10 ms
    per_piece = MIC_CHUNK_BYTES // 2

    def arrival(sample_index: int) -> float:
        return arrivals[min(sample_index // per_piece, len(arrivals) - 1)]

    def index_at(moment: float) -> int:
        for number, arrived in enumerate(arrivals):
            if arrived >= moment:
                return number * per_piece
        return len(samples)

    first_send = index_at(marks[0].at)
    heard = []
    for mark in marks:
        background = [tone_level(samples, start, window, MIC_RATE, mark.hz) for start in range(0, max(first_send - window, 0), window)]
        floor = sorted(background)[len(background) // 2] if background else 1e-6
        start, end = index_at(mark.at), index_at(mark.at + 3.0)
        levels = [(tone_level(samples, at, window, MIC_RATE, mark.hz), at) for at in range(start, max(end - window, start), window)]
        loudest = max(levels, default=(0.0, start))
        onset = next((at for level, at in levels if db(level) > db(floor) + 12), None)
        delay = arrival(onset) - mark.at if onset is not None else None
        heard.append(Heard(mark, delay, db(loudest[0]), db(floor)))
    return heard


def write_wav(path: Path, data: bytes, rate: int) -> None:
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(data)


# ---- the modes --------------------------------------------------------------------------------------------------


def probe(cam: Camera) -> None:
    session = RtspSession(cam, setting_seconds(CONNECT_TIMEOUT_S))
    try:
        base, tracks = session.describe()
    finally:
        session.close()
    print(f"{cam.host}, {cam.speaker_path}, base {base}")
    for track in tracks:
        print(f"  {track.media:6} {track.codec:24} {track.direction or '-':9} {track.control}")


def out_folder() -> Path:
    folder = OUT_ROOT / time.strftime("door-test-%Y-%m-%d-%H%M%S")
    folder.mkdir(parents=True)
    return folder


def listen(cam: Camera, seconds: float) -> None:
    mic = Recorder(cam)
    mic.wait_for_sound(setting_seconds(MIC_TIMEOUT_S))
    time.sleep(seconds)
    data, _ = mic.stop()
    folder = out_folder()
    write_wav(folder / "mic.wav", data, MIC_RATE)
    samples = struct.unpack(f"<{len(data) // 2}h", data)
    rms = math.sqrt(sum(sample * sample for sample in samples) / max(len(samples), 1)) / 32768
    print(f"{len(samples) / MIC_RATE:.1f} s recorded, level {db(rms):.1f} dBFS -> {folder.relative_to(REPO_ROOT)}/mic.wav")


async def _hear(room: str, seconds: float, say: str) -> None:
    channel = PortalChannel()
    async with channel.listen(room) as listening:
        opened = time.monotonic()
        speaker = None
        if say:
            outbound = OutboundMessage(
                channel="portal", channel_id=room, recipient=room, text=say, metadata={}, parts=[ReplyPart("aifred", say)],
            )
            turn = InboundMessage(channel="portal", channel_id=room, sender="system", text="", timestamp=datetime.now())
            speaker = asyncio.create_task(channel.send_reply(outbound, turn))
            print(f"The door speaks: {say!r}")
        print(f"Listening at {room} for {seconds:.0f} s ...")
        count = 0
        while (remaining := opened + seconds - time.monotonic()) > 0:
            if (heard := await listening.next_utterance(remaining)) is None:
                break
            count += 1
            utterance = heard.utterance
            print(
                f"+{utterance.ended - opened:5.1f} s  end of the speech recognised (utterance of {utterance.duration_s:.1f} s, "
                f"peaking at {utterance.peak_db:.1f} dBFS over a background of {utterance.floor_db:.1f}, ended by {utterance.reason})"
                f" -> text after {heard.delay_s * 1000:.0f} ms (recognition {heard.stt_s * 1000:.0f} ms on {heard.device}): "
                f"{heard.text!r}",
            )
        print(f"{count} utterance(s) with text in {seconds:.0f} s")
        if speaker is not None:
            await speaker       # a failed sentence (TTS, camera) ends the test with its reason


def hear(door_name: str | None, seconds: float, say: str, overrides: list[str]) -> None:
    """Listens at the door of the table as the channel does, ``seconds`` long; ``say`` is spoken at the door first."""
    if overrides:
        raise ValueError(f"hear works through the door of the table as the channel does: without --{', --'.join(overrides)}")
    if (room := chosen_door(door_name)) is None:
        raise ValueError("hear needs a door in the Portal settings")
    asyncio.run(_hear(room, seconds, say))


def prepare(text: str) -> tuple[Programme, Path]:
    """What goes to the speaker, written as sent.wav into a new folder."""
    show = programme(text)
    folder = out_folder()
    write_wav(folder / "sent.wav", struct.pack(f"<{len(show.samples)}h", *show.samples), SEND_RATE)
    return show, folder


def play(cam: Camera, text: str) -> None:
    show, folder = prepare(text)

    mic = Recorder(cam)
    mic.wait_for_sound(setting_seconds(MIC_TIMEOUT_S))
    time.sleep(2.0)                                # background before anything sounds
    result = speak(cam, SampleStream.complete(show.samples), threading.Event(), setting_seconds(CONNECT_TIMEOUT_S))
    time.sleep(3.0)                              # what the stream still brings
    data, arrivals = mic.stop()
    write_wav(folder / "mic.wav", data, MIC_RATE)

    heard = heard_sounds(data, arrivals, [replace(mark, at=result.sent.started + mark.at) for mark in show.marks])
    lines = [
        f"Camera {cam.host}, speaker {cam.speaker_path}, microphone {cam.mic_path}",
        f"Backchannel opened in {result.open_s * 1000:.0f} ms (DESCRIBE, SETUP, PLAY)",
        f"Sent {len(show.samples) / SEND_RATE:.1f} s: {', '.join(mark.name for mark in show.marks)}, then the sentence",
    ]
    for item in heard:
        delay = f"{item.delay_s * 1000:.0f} ms" if item.delay_s is not None else "not heard"
        lines.append(
            f"{item.mark.name} ({item.mark.hz:.0f} Hz): back in the microphone after {delay}, loudest {item.level_db:.1f} dBFS "
            f"over a background of {item.floor_db:.1f} dBFS",
        )
    lines.append("The delay is the whole loop: sending, speaker, microphone, the camera's stream to AIfred.")
    report = "\n".join(lines)
    (folder / "report.txt").write_text(report + "\n", encoding="utf-8")
    print(report)
    print(f"Files: {folder.relative_to(REPO_ROOT)}/ (sent.wav, mic.wav, report.txt)")


# What the command line replaces of the door's camera for this run: option -> field of ``Camera``.
OVERRIDES = ("host", "port", "user", "password", "speaker_path", "mic_path")


def chosen_door(door_name: str | None) -> str | None:
    """The named door, the only door, or ``None`` when the table has no door; several doors and no name is an error."""
    names = door_names()
    if door_name is None and len(names) > 1:
        raise ValueError(f"Several doors, pick one with --door: {', '.join(names)}")
    return door_name if door_name is not None else (names[0] if names else None)


def base_camera(door_name: str | None) -> Camera:
    """The camera the options start from: the named door, the only door, or (no door in the table) the defaults."""
    if (name := chosen_door(door_name)) is not None:
        return door(name)
    return Camera("", DEFAULT_PORT, "", "", DEFAULT_SPEAKER_STREAM, DEFAULT_MIC_STREAM)


def camera_of(args: argparse.Namespace) -> Camera:
    """The door's camera (``doors.json`` and the .env), single values replaced by the command line."""
    camera = replace(base_camera(args.door), **{
        option: getattr(args, option) for option in OVERRIDES if getattr(args, option) is not None
    })
    missing = [name for name, value in (("host", camera.host), ("user", camera.user), ("password", camera.password)) if not value]
    if missing:
        raise ValueError(f"The camera's {', '.join(missing)} is not set: add a door in the Portal settings or give it on the command line")
    return camera


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("mode", choices=["probe", "prepare", "listen", "hear", "play"])
    parser.add_argument("--door", help="the door (name in the Portal's table); without it the only door")
    parser.add_argument("--host", help="the camera's address (default: the door's)")
    parser.add_argument("--port", type=int, help="the RTSP port")
    parser.add_argument("--user", help="the camera's user")
    parser.add_argument("--password", help="the camera's password")
    parser.add_argument("--speaker-path", help="stream that offers the backchannel")
    parser.add_argument("--mic-path", help="stream whose audio track is the microphone")
    parser.add_argument("--seconds", type=float, default=10.0, help="listen, hear: how long")
    parser.add_argument("--text", default=SENTENCE, help="play: the sentence after the sounds ('' = only the sounds)")
    parser.add_argument("--say", default="", help="hear: a sentence the door speaks first (the echo must not become an utterance)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.mode == "prepare":
        show, folder = prepare(args.text)
        print(f"{len(show.samples) / SEND_RATE:.1f} s -> {folder.relative_to(REPO_ROOT)}/sent.wav")
        return
    try:
        if args.mode == "hear":
            hear(args.door, args.seconds, args.say, [option for option in OVERRIDES if getattr(args, option) is not None])
            return
        cam = camera_of(args)
        if args.mode == "probe":
            probe(cam)
        elif args.mode == "listen":
            listen(cam, args.seconds)
        else:
            play(cam, args.text)
    except (BackchannelError, KeyError, ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
