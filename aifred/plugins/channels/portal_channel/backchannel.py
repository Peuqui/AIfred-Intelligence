"""The speaker of a camera as ONVIF backchannel of its RTSP server (the one place; the channel and its test script use it).

The camera offers its speaker as a third track of the RTSP stream (G.711 µ-law 8 kHz, ``sendonly``), only when
DESCRIBE carries ``Require: www.onvif.org/ver20/backchannel``. Sending: SETUP of that track over TCP, PLAY, then RTP
packets of 20 ms interleaved on the RTSP connection, in real time, from a ``SampleStream`` that is filled while it is sent.
ffmpeg cannot send on a backchannel, so this module talks RTSP itself. Stdlib only (the test script imports it before the rest of the application).
"""

from __future__ import annotations

import base64
import hashlib
import random
import re
import socket
import struct
import subprocess
import threading
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote

BACKCHANNEL = "www.onvif.org/ver20/backchannel"
SEND_RATE = 8000          # the backchannel's PCMU clock
PACKET_SAMPLES = 160      # 20 ms per RTP packet


class BackchannelError(Exception):
    """The camera does not offer what sending needs (no backchannel track, another codec). A camera that cannot be
    reached or refuses the login raises ``ConnectionError``/``OSError`` instead."""


# ---- the camera -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Camera:
    host: str
    port: int
    user: str
    password: str
    speaker_path: str   # the stream whose DESCRIBE offers the backchannel
    mic_path: str       # the stream whose audio track is the microphone

    def url(self, path: str) -> str:
        return f"rtsp://{self.host}:{self.port}/{path}"

    def url_with_login(self, path: str) -> str:
        return f"rtsp://{quote(self.user, safe='')}:{quote(self.password, safe='')}@{self.host}:{self.port}/{path}"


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

    def __init__(self, cam: Camera, connect_timeout_s: float) -> None:
        """``connect_timeout_s``: how long the TCP connect and every read of the camera's answers wait (a setting of the
        form, given by the caller: this module knows no configuration)."""
        self.cam = cam
        self.sock = socket.create_connection((cam.host, cam.port), timeout=connect_timeout_s)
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
            lines = [f"{method} {uri} RTSP/1.0", f"CSeq: {self.cseq}", "User-Agent: AIfred Portal"]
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
            raise BackchannelError(
                "The camera offers no backchannel track: " + ", ".join(f"{t.media} {t.codec} {t.direction}" for t in tracks))
        track = speakers[0]
        if "PCMU/8000" not in track.codec:
            raise BackchannelError(f"The backchannel wants {track.codec}, sending is PCMU/8000")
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


def scaled(samples: Sequence[int], factor: float) -> list[int]:
    """The samples ``factor`` times as loud (in amplitude; 1.0 leaves them as they are)."""
    return list(samples) if factor == 1.0 else [round(sample * factor) for sample in samples]


def ffmpeg_command(input_args: Sequence[str]) -> list[str]:
    """ffmpeg's command line for the input (its arguments, e.g. ``["-i", "file.mp3"]``) as 8 kHz mono samples on standard
    output, the backchannel's format (the one place: a file and a stream are converted with the same output)."""
    return ["ffmpeg", "-loglevel", "error", *input_args, "-ar", str(SEND_RATE), "-ac", "1", "-f", "s16le", "-"]


def unpacked(pcm: bytes) -> list[int]:
    """16-bit little-endian samples as numbers (an even number of bytes)."""
    return list(struct.unpack(f"<{len(pcm) // 2}h", pcm))


def ffmpeg_samples(input_args: Sequence[str], data: bytes | None = None) -> list[int]:
    """What ffmpeg makes of the input (its arguments, e.g. ``["-i", "file.mp3"]``; ``data``: what it reads from
    ``pipe:0``) as 8 kHz mono samples, the backchannel's format. Blocking: a caller on an event loop runs it in a
    thread. Raises ``RuntimeError`` with ffmpeg's message when it fails."""
    done = subprocess.run(ffmpeg_command(input_args), input=data, capture_output=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({done.returncode}): {done.stderr.decode(errors='replace').strip()[:300]}")
    return unpacked(done.stdout)


class SampleStream:
    """The samples of one announcement on their way to the speaker, from the one who makes them to the one who sends.

    The producer ``put``s the samples as they are made (each piece at the stream's volume) and ends with ``close``; the sender
    (``send``) takes one RTP packet after the other in real time. Thread-safe: the producer is on the event loop, the sender
    in its own thread. The stream starts with ``lead_s`` of silence (``speech_from`` samples that come before the speech);
    ``close`` adds ``tail_s`` of silence behind the last piece."""

    def __init__(self, lead_s: float = 0.0, volume: float = 1.0) -> None:
        self._samples: deque[int] = deque(silence(lead_s))
        self.speech_from = len(self._samples)
        self._volume = volume
        self._closed = False
        self._lock = threading.Lock()

    @classmethod
    def complete(cls, samples: Sequence[int]) -> SampleStream:
        """A stream that has all its samples already (a recording, a programme made beforehand), closed."""
        stream = cls()
        stream.put(samples)
        stream.close()
        return stream

    def put(self, samples: Sequence[int]) -> None:
        with self._lock:
            self._samples.extend(scaled(samples, self._volume))

    def close(self, tail_s: float = 0.0) -> None:
        with self._lock:
            self._samples.extend(silence(tail_s))
            self._closed = True

    def next_packet(self) -> tuple[list[int], bool] | None:
        """The samples of the next packet and whether they are a gap (the producer is late: silence, nothing is taken, so
        the speech goes on where it was); ``None`` when everything is sent. The last packet is padded with silence."""
        with self._lock:
            if len(self._samples) >= PACKET_SAMPLES or (self._closed and self._samples):
                taken = [self._samples.popleft() for _ in range(min(PACKET_SAMPLES, len(self._samples)))]
                return [*taken, *[0] * (PACKET_SAMPLES - len(taken))], False
            if self._closed:
                return None
            return [0] * PACKET_SAMPLES, True


@dataclass(frozen=True)
class Sent:
    """How sending a stream went: the monotonic time of the first packet and of the first packet with speech in it
    (``None`` if there was none), how long it took, how long it was bridged with silence for want of samples (the producer
    was late), and whether ``stop`` ended it before the stream was sent to its end."""

    started: float
    first_speech: float | None
    sent_s: float
    bridged_s: float
    stopped: bool


def send(session: RtspSession, source: SampleStream, stop: threading.Event) -> Sent:
    """Plays the stream as RTP in real time (20 ms packets) until it is sent to its end or ``stop`` is set (checked
    before every packet and while waiting for the next). A packet the producer has not made in time is silence: the clock
    of the packets goes on, there is no gap in the packet stream."""
    sequence, timestamp, ssrc = random.randrange(65536), random.randrange(2**32), random.randrange(2**32)
    started = time.monotonic()
    number = taken = gaps = 0
    first_speech: float | None = None
    stopped = False
    while True:
        if stop.is_set():
            stopped = True
            break
        if (packet := source.next_packet()) is None:
            break
        samples, is_gap = packet
        header = struct.pack(">BBHII", 0x80, 0x80 if number == 0 else 0, sequence, timestamp, ssrc)
        payload = header + bytes(mulaw(sample) for sample in samples)
        session.sock.sendall(b"$\x00" + struct.pack(">H", len(payload)) + payload)
        if is_gap:
            gaps += 1
        else:
            taken += PACKET_SAMPLES
            if first_speech is None and taken > source.speech_from:
                first_speech = time.monotonic()
        number += 1
        sequence = (sequence + 1) % 65536
        timestamp = (timestamp + PACKET_SAMPLES) % 2**32
        pause = started + number * PACKET_SAMPLES / SEND_RATE - time.monotonic()
        if pause > 0 and stop.wait(pause):
            stopped = True
            break
    return Sent(started, first_speech, time.monotonic() - started, gaps * PACKET_SAMPLES / SEND_RATE, stopped)


@dataclass(frozen=True)
class Spoken:
    """How one ``speak`` went: the time the backchannel took to open (DESCRIBE, SETUP, PLAY) and how sending went."""

    open_s: float
    sent: Sent


def speak(cam: Camera, source: SampleStream, stop: threading.Event, connect_timeout_s: float) -> Spoken:
    """One announcement: opens a backchannel session, sends the stream in real time until it is over or ``stop`` is set,
    ends the session (TEARDOWN) and closes the connection (one session per announcement). Blocking for as long as the
    stream lasts; a caller on an event loop runs it in a thread. A camera that cannot be reached, refuses the login or
    offers no backchannel raises (``OSError``, ``ConnectionError``, ``BackchannelError``); ``stop`` set during the opening
    is only seen when the opening is over. ``connect_timeout_s``: see ``RtspSession``."""
    opening = time.monotonic()
    session = RtspSession(cam, connect_timeout_s)
    drain_stop = threading.Event()
    try:
        session.open_backchannel()
        open_s = time.monotonic() - opening
        threading.Thread(target=drain, args=(session.sock, drain_stop), daemon=True).start()
        sent = send(session, source, stop)
        session.teardown()
    finally:
        drain_stop.set()
        session.close()
    return Spoken(open_s, sent)
