#!/usr/bin/env python3
"""Audio test of a camera at the door: does its speaker play what AIfred sends, how long does it take, and how
loud does its own microphone hear it again (echo)?

The camera offers its speaker as the ONVIF backchannel of its RTSP server (a third track, G.711 µ-law 8 kHz,
``sendonly``, only when DESCRIBE carries ``Require: www.onvif.org/ver20/backchannel``); its microphone is the
AAC track of every stream (report ``data/research/reolink_zwei_wege_audio_2026-11-30.md``). This script talks
RTSP itself: ffmpeg cannot send on a backchannel.

Modes::

    # What the camera offers, nothing played, nothing recorded
    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.tools.vigilantia.scripts.door_audio_test probe

    # Only build what would be sent (beeps and the sentence) as sent.wav, nothing played
    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.tools.vigilantia.scripts.door_audio_test prepare

    # Only the microphone, N seconds
    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.tools.vigilantia.scripts.door_audio_test listen --seconds 10

    # Speaker test: three beeps and a spoken sentence while the microphone records, then the evaluation
    AIFRED_CLI_MODE=1 venv/bin/python -m aifred.plugins.tools.vigilantia.scripts.door_audio_test play

``play`` sounds at the door and ``listen`` records it: both only with Peuqui there (his decision, 02.12.2026).
The microphone's ffmpeg gets the camera's login in its URL (visible in the process list of this machine while it runs).
What they record lies in ``.agent-orc/previews/door-test-<time>/`` (sent.wav, mic.wav, report.txt).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import math
import os
import random
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[5]  # aifred/plugins/tools/<plugin>/scripts/<script>.py
sys.path.insert(0, str(REPO_ROOT))
# A helper, not the app: without CLI mode the first log line of an imported aifred resets the service's live debug log.
os.environ.setdefault("AIFRED_CLI_MODE", "1")

BACKCHANNEL = "www.onvif.org/ver20/backchannel"
SEND_RATE = 8000          # the backchannel's PCMU clock
PACKET_SAMPLES = 160      # 20 ms per RTP packet
MIC_RATE = 16000          # what ffmpeg delivers of the microphone
MIC_CHUNK = 640           # bytes read at a time: 20 ms of 16-bit mono
BEEP_HZ = 1000.0
BEEP_SECONDS = 0.25
BEEP_GAP_SECONDS = 0.75
BEEP_COUNT = 3
BEEP_LEVEL = 0.3          # of full scale, about -10 dBFS
SENTENCE = "Hallo, hier spricht AIfred. Das ist ein Test der Türkamera."
OUT_ROOT = REPO_ROOT / ".agent-orc" / "previews"


# ---- the camera -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Camera:
    name: str
    host: str
    port: int
    user: str
    password: str
    speaker_path: str
    mic_path: str

    def url(self, path: str) -> str:
        return f"rtsp://{self.host}:{self.port}/{path}"

    def url_with_login(self, path: str) -> str:
        from urllib.parse import quote

        return f"rtsp://{quote(self.user, safe='')}:{quote(self.password, safe='')}@{self.host}:{self.port}/{path}"


def camera(name: str, speaker_path: str, mic_path: str) -> Camera:
    """The RTSP camera of that name from Vigilantia's settings, its login from the credential broker."""
    from aifred.lib.credential_broker import broker
    from aifred.plugins.tools.vigilantia.vision_settings import load_vision_settings

    entries = [entry for entry in load_vision_settings().get("rtsp_cameras", []) if entry.get("name") == name]
    if not entries:
        raise SystemExit(f"No RTSP camera named {name!r} in Vigilantia's settings")
    entry = entries[0]
    cred = f"rtsp_{entry['cred']}"
    return Camera(
        name, str(entry["host"]), int(entry.get("port", 554)),
        broker.get(cred, "user"), broker.get(cred, "password"), speaker_path, mic_path,
    )


# ---- RTSP with the backchannel ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Track:
    media: str
    codec: str
    direction: str
    control: str


def tracks_of(sdp: str) -> list[Track]:
    """The media sections of an SDP: kind, first codec, direction and control."""
    tracks = []
    for section in sdp.split("\nm=")[1:]:
        lines = [line.strip() for line in ("m=" + section).splitlines()]
        media = lines[0][2:].split()[0]
        rtpmaps = [line.split(None, 1)[1] for line in lines if line.startswith("a=rtpmap:")]
        direction = next((line[2:] for line in lines if line in ("a=sendonly", "a=recvonly", "a=sendrecv", "a=inactive")), "")
        control = next((line[len("a=control:"):] for line in lines if line.startswith("a=control:")), "")
        tracks.append(Track(media, rtpmaps[0] if rtpmaps else lines[0], direction, control))
    return tracks


class RtspSession:
    """One RTSP connection over TCP, RTP interleaved on it; Digest or Basic login on the first 401."""

    def __init__(self, cam: Camera) -> None:
        self.cam = cam
        self.sock = socket.create_connection((cam.host, cam.port), timeout=10)
        self.cseq = 0
        self.auth: dict[str, str] = {}
        self.session = ""
        self.base = ""
        self._buffer = b""

    def close(self) -> None:
        self.sock.close()

    def _authorization(self, method: str, uri: str) -> str:
        if not self.auth:
            return ""
        if self.auth["scheme"] == "basic":
            import base64

            return "Basic " + base64.b64encode(f"{self.cam.user}:{self.cam.password}".encode()).decode()

        def md5(text: str) -> str:
            return hashlib.md5(text.encode()).hexdigest()

        realm, nonce = self.auth["realm"], self.auth["nonce"]
        response = md5(f"{md5(f'{self.cam.user}:{realm}:{self.cam.password}')}:{nonce}:{md5(f'{method}:{uri}')}")
        return f'Digest username="{self.cam.user}", realm="{realm}", nonce="{nonce}", uri="{uri}", response="{response}"'

    def _read_response(self) -> tuple[int, dict[str, str], str]:
        while True:
            # Interleaved data before the answer (RTCP of the camera) is skipped.
            while self._buffer[:1] == b"$":
                if len(self._buffer) < 4:
                    self._buffer += self.sock.recv(65536)
                    continue
                length = struct.unpack(">H", self._buffer[2:4])[0]
                while len(self._buffer) < 4 + length:
                    self._buffer += self.sock.recv(65536)
                self._buffer = self._buffer[4 + length:]
            if b"\r\n\r\n" in self._buffer:
                break
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("The camera closed the RTSP connection")
            self._buffer += chunk
        head, self._buffer = self._buffer.split(b"\r\n\r\n", 1)
        lines = head.decode(errors="replace").split("\r\n")
        status = int(lines[0].split()[1])
        headers = {}
        for line in lines[1:]:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0"))
        while len(self._buffer) < length:
            self._buffer += self.sock.recv(65536)
        body, self._buffer = self._buffer[:length], self._buffer[length:]
        return status, headers, body.decode(errors="replace")

    def request(self, method: str, uri: str, headers: dict[str, str] | None = None) -> tuple[dict[str, str], str]:
        for attempt in (1, 2):
            self.cseq += 1
            lines = [f"{method} {uri} RTSP/1.0", f"CSeq: {self.cseq}", "User-Agent: AIfred door audio test"]
            authorization = self._authorization(method, uri)
            if authorization:
                lines.append(f"Authorization: {authorization}")
            if self.session:
                lines.append(f"Session: {self.session}")
            lines += [f"{key}: {value}" for key, value in (headers or {}).items()]
            self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            status, answer, body = self._read_response()
            if status == 401 and attempt == 1:
                challenge = answer.get("www-authenticate", "")
                if challenge.lower().startswith("digest"):
                    fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
                    self.auth = {"scheme": "digest", "realm": fields["realm"], "nonce": fields["nonce"]}
                else:
                    self.auth = {"scheme": "basic"}
                continue
            if status != 200:
                raise ConnectionError(f"{method} answered {status}")
            return answer, body
        raise ConnectionError(f"{method}: login refused")

    def describe(self) -> tuple[str, list[Track]]:
        uri = self.cam.url(self.cam.speaker_path)
        answer, sdp = self.request("DESCRIBE", uri, {"Accept": "application/sdp", "Require": BACKCHANNEL})
        return answer.get("content-base", uri + "/"), tracks_of(sdp)

    def open_backchannel(self) -> None:
        base, tracks = self.describe()
        speakers = [track for track in tracks if track.media == "audio" and track.direction == "sendonly"]
        if not speakers:
            raise SystemExit("The camera offers no backchannel track: " + ", ".join(f"{t.media} {t.codec} {t.direction}" for t in tracks))
        track = speakers[0]
        if "PCMU/8000" not in track.codec:
            raise SystemExit(f"The backchannel wants {track.codec}, this test sends PCMU/8000")
        control = track.control if track.control.startswith("rtsp://") else base.rstrip("/") + "/" + track.control
        answer, _ = self.request("SETUP", control, {
            "Transport": "RTP/AVP/TCP;unicast;interleaved=0-1", "Require": BACKCHANNEL,
        })
        self.session = answer["session"].split(";")[0]
        self.base = base
        self.request("PLAY", base, {"Range": "npt=0.000-", "Require": BACKCHANNEL})

    def teardown(self) -> None:
        """Ends the session; the answer is not awaited (the drain thread reads it), the socket closes next."""
        self.cseq += 1
        lines = [f"TEARDOWN {self.base} RTSP/1.0", f"CSeq: {self.cseq}", f"Session: {self.session}",
                 f"Authorization: {self._authorization('TEARDOWN', self.base)}"]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())


def drain(sock: socket.socket, stop: threading.Event) -> None:
    """Reads what the camera sends during playback (RTCP, answers), so its side never blocks on us."""
    sock.settimeout(0.2)
    while not stop.is_set():
        try:
            if not sock.recv(65536):
                return
        except TimeoutError:
            continue
        except OSError:
            return


# ---- audio ------------------------------------------------------------------------------------------------------


_MULAW_SEGMENT_ENDS = (0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF, 0x1FFF)


def mulaw(sample: int) -> int:
    """One 16-bit sample as G.711 µ-law, the reference algorithm (Sun's g711.c, as Python's audioop encodes)."""
    value = sample >> 2                                    # 14 bits
    mask = 0xFF
    if value < 0:
        value, mask = -value, 0x7F
    value = min(value, 8159) + 33                          # clip, bias
    segment = next((number for number, end in enumerate(_MULAW_SEGMENT_ENDS) if value <= end), 8)
    if segment == 8:
        return 0x7F ^ mask
    return ((segment << 4) | ((value >> (segment + 1)) & 0x0F)) ^ mask


def silence(seconds: float) -> list[int]:
    return [0] * int(seconds * SEND_RATE)


def beep() -> list[int]:
    samples = int(BEEP_SECONDS * SEND_RATE)
    fade = int(0.005 * SEND_RATE)
    out = []
    for index in range(samples):
        envelope = min(1.0, index / fade, (samples - index) / fade)
        out.append(int(BEEP_LEVEL * 32767 * envelope * math.sin(2 * math.pi * BEEP_HZ * index / SEND_RATE)))
    return out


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
            pcm = subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-i", file.name, "-ar", str(SEND_RATE), "-ac", "1", "-f", "s16le", "-"],
                check=True, capture_output=True,
            ).stdout
        samples += list(struct.unpack(f"<{len(pcm) // 2}h", pcm))
    return samples


@dataclass
class Programme:
    """What goes to the speaker, and when each beep starts in it (seconds from the first sample)."""

    samples: list[int] = field(default_factory=list)
    beep_starts: list[float] = field(default_factory=list)

    def add(self, samples: list[int], *, is_beep: bool = False) -> None:
        if is_beep:
            self.beep_starts.append(len(self.samples) / SEND_RATE)
        self.samples += samples


def programme(text: str) -> Programme:
    show = Programme()
    show.add(silence(0.5))
    for number in range(BEEP_COUNT):
        show.add(beep(), is_beep=True)
        show.add(silence(BEEP_GAP_SECONDS))
    show.add(silence(0.5))
    if text:
        show.add(spoken(text))
    show.add(silence(0.5))
    return show


def send(session: RtspSession, samples: list[int]) -> float:
    """Plays the samples as RTP in real time (20 ms packets); returns the monotonic time of the first packet."""
    sequence, timestamp, ssrc = random.randrange(65536), random.randrange(2**32), random.randrange(2**32)
    padded = samples + [0] * (-len(samples) % PACKET_SAMPLES)
    started = time.monotonic()
    for number, offset in enumerate(range(0, len(padded), PACKET_SAMPLES)):
        payload = bytes(mulaw(sample) for sample in padded[offset:offset + PACKET_SAMPLES])
        header = struct.pack(">BBHII", 0x80, (0x80 if number == 0 else 0) | 0, sequence, timestamp, ssrc)
        packet = header + payload
        session.sock.sendall(b"$\x00" + struct.pack(">H", len(packet)) + packet)
        sequence = (sequence + 1) % 65536
        timestamp = (timestamp + PACKET_SAMPLES) % 2**32
        pause = started + (number + 1) * PACKET_SAMPLES / SEND_RATE - time.monotonic()
        if pause > 0:
            time.sleep(pause)
    return started


# ---- the microphone ---------------------------------------------------------------------------------------------


class Microphone:
    """The camera's microphone through ffmpeg as 16 kHz samples, each 20 ms piece with the time it arrived."""

    def __init__(self, cam: Camera) -> None:
        self.process = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", cam.url_with_login(cam.mic_path),
             "-vn", "-ac", "1", "-ar", str(MIC_RATE), "-f", "s16le", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.pieces: list[tuple[float, bytes]] = []
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        assert self.process.stdout is not None
        while chunk := self.process.stdout.read(MIC_CHUNK):
            self.pieces.append((time.monotonic(), chunk))

    def wait_for_sound(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while not self.pieces:
            if time.monotonic() > deadline or self.process.poll() is not None:
                error = self.process.stderr.read().decode() if self.process.stderr else ""
                raise SystemExit(f"The microphone delivers nothing: {error.strip()[:300]}")
            time.sleep(0.05)

    def stop(self) -> tuple[bytes, list[float]]:
        """All samples and, per sample offset of each piece, when it arrived."""
        self.process.terminate()
        self.process.wait(timeout=5)
        self._reader.join(timeout=5)
        return b"".join(chunk for _, chunk in self.pieces), [arrived for arrived, _ in self.pieces]


def tone_level(samples: list[int], start: int, length: int, rate: int) -> float:
    """The level of BEEP_HZ in a window (Goertzel), as amplitude of full scale."""
    coefficient = 2 * math.cos(2 * math.pi * BEEP_HZ / rate)
    previous = before = 0.0
    for sample in samples[start:start + length]:
        previous, before = sample / 32768 + coefficient * previous - before, previous
    power = previous * previous + before * before - coefficient * previous * before
    return math.sqrt(max(power, 0.0)) * 2 / length


def db(value: float) -> float:
    return 20 * math.log10(max(value, 1e-9))


@dataclass
class Heard:
    beep: int
    delay_s: float | None
    level_db: float


def heard_beeps(mic: bytes, arrivals: list[float], beep_times: list[float]) -> tuple[list[Heard], float]:
    """Per beep the delay until the microphone's stream carried it and its level; and the background level."""
    samples = list(struct.unpack(f"<{len(mic) // 2}h", mic))
    window = MIC_RATE // 100                       # 10 ms
    per_piece = MIC_CHUNK // 2

    def arrival(sample_index: int) -> float:
        return arrivals[min(sample_index // per_piece, len(arrivals) - 1)]

    def index_at(moment: float) -> int:
        for number, arrived in enumerate(arrivals):
            if arrived >= moment:
                return number * per_piece
        return len(samples)

    first_send = index_at(beep_times[0])
    background = [tone_level(samples, start, window, MIC_RATE) for start in range(0, max(first_send - window, 0), window)]
    floor = sorted(background)[len(background) // 2] if background else 1e-6
    heard = []
    for number, sent_at in enumerate(beep_times, 1):
        start, end = index_at(sent_at), index_at(sent_at + 3.0)
        levels = [(tone_level(samples, at, window, MIC_RATE), at) for at in range(start, max(end - window, start), window)]
        loudest = max(levels, default=(0.0, start))
        onset = next((at for level, at in levels if db(level) > db(floor) + 12), None)
        delay = arrival(onset) - sent_at if onset is not None else None
        heard.append(Heard(number, delay, db(loudest[0])))
    return heard, db(floor)


def write_wav(path: Path, data: bytes, rate: int) -> None:
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(data)


# ---- the modes --------------------------------------------------------------------------------------------------


def probe(cam: Camera) -> None:
    session = RtspSession(cam)
    try:
        base, tracks = session.describe()
    finally:
        session.close()
    print(f"{cam.name} ({cam.host}), {cam.speaker_path}, base {base}")
    for track in tracks:
        print(f"  {track.media:6} {track.codec:24} {track.direction or '-':9} {track.control}")


def out_folder() -> Path:
    folder = OUT_ROOT / time.strftime("door-test-%Y-%m-%d-%H%M%S")
    folder.mkdir(parents=True)
    return folder


def listen(cam: Camera, seconds: float) -> None:
    mic = Microphone(cam)
    mic.wait_for_sound(10)
    time.sleep(seconds)
    data, _ = mic.stop()
    folder = out_folder()
    write_wav(folder / "mic.wav", data, MIC_RATE)
    samples = struct.unpack(f"<{len(data) // 2}h", data)
    rms = math.sqrt(sum(sample * sample for sample in samples) / max(len(samples), 1)) / 32768
    print(f"{len(samples) / MIC_RATE:.1f} s recorded, level {db(rms):.1f} dBFS -> {folder.relative_to(REPO_ROOT)}/mic.wav")


def prepare(text: str) -> tuple[Programme, Path]:
    """What goes to the speaker, written as sent.wav into a new folder."""
    show = programme(text)
    folder = out_folder()
    write_wav(folder / "sent.wav", struct.pack(f"<{len(show.samples)}h", *show.samples), SEND_RATE)
    return show, folder


def play(cam: Camera, text: str) -> None:
    show, folder = prepare(text)

    mic = Microphone(cam)
    mic.wait_for_sound(10)
    time.sleep(2.0)                                # background before anything sounds
    session = RtspSession(cam)
    stop = threading.Event()
    setup_started = time.monotonic()
    try:
        session.open_backchannel()
        setup_s = time.monotonic() - setup_started
        drainer = threading.Thread(target=drain, args=(session.sock, stop), daemon=True)
        drainer.start()
        started = send(session, show.samples)
        session.teardown()
    finally:
        stop.set()
        session.close()
    time.sleep(3.0)                                # what the stream still brings
    data, arrivals = mic.stop()
    write_wav(folder / "mic.wav", data, MIC_RATE)

    heard, floor = heard_beeps(data, arrivals, [started + at for at in show.beep_starts])
    lines = [
        f"Camera {cam.name} ({cam.host}), speaker {cam.speaker_path}, microphone {cam.mic_path}",
        f"Backchannel opened in {setup_s * 1000:.0f} ms (DESCRIBE, SETUP, PLAY)",
        f"Sent {len(show.samples) / SEND_RATE:.1f} s: {BEEP_COUNT} beeps of {BEEP_HZ:.0f} Hz at {db(BEEP_LEVEL):.0f} dBFS, then the sentence",
        f"Background at {BEEP_HZ:.0f} Hz in the microphone: {floor:.1f} dBFS",
    ]
    for item in heard:
        delay = f"{item.delay_s * 1000:.0f} ms" if item.delay_s is not None else "not heard"
        lines.append(f"Beep {item.beep}: back in the microphone after {delay}, loudest {item.level_db:.1f} dBFS")
    lines.append("The delay is the whole loop: sending, speaker, microphone, the camera's stream to AIfred.")
    report = "\n".join(lines)
    (folder / "report.txt").write_text(report + "\n", encoding="utf-8")
    print(report)
    print(f"Files: {folder.relative_to(REPO_ROOT)}/ (sent.wav, mic.wav, report.txt)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("mode", choices=["probe", "prepare", "listen", "play"])
    parser.add_argument("--camera", default="Reolink", help="name of the RTSP camera in Vigilantia")
    parser.add_argument("--speaker-path", default="h264Preview_01_main", help="stream that offers the backchannel")
    parser.add_argument("--mic-path", default="h264Preview_01_sub", help="stream whose audio track is the microphone")
    parser.add_argument("--seconds", type=float, default=10.0, help="listen: how long")
    parser.add_argument("--text", default=SENTENCE, help="play: the sentence after the beeps ('' = only beeps)")
    args = parser.parse_args()
    if args.mode == "prepare":
        show, folder = prepare(args.text)
        print(f"{len(show.samples) / SEND_RATE:.1f} s -> {folder.relative_to(REPO_ROOT)}/sent.wav")
        return
    cam = camera(args.camera, args.speaker_path, args.mic_path)
    if args.mode == "probe":
        probe(cam)
    elif args.mode == "listen":
        listen(cam, args.seconds)
    else:
        play(cam, args.text)


if __name__ == "__main__":
    main()
