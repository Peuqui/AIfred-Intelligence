"""The speaker of a camera as ONVIF backchannel of its RTSP server (the one place; the channel and its test script use it).

The camera offers its speaker as a third track of the RTSP stream (G.711 µ-law 8 kHz, ``sendonly``), only when
DESCRIBE carries ``Require: www.onvif.org/ver20/backchannel``. Sending: SETUP of that track over TCP, PLAY, then RTP
packets of 20 ms interleaved on the RTSP connection, in real time. ffmpeg cannot send on a backchannel, so this module
talks RTSP itself. Stdlib only (the test script imports it before the rest of the application).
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
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import quote

BACKCHANNEL = "www.onvif.org/ver20/backchannel"
SEND_RATE = 8000          # the backchannel's PCMU clock
PACKET_SAMPLES = 160      # 20 ms per RTP packet
CONNECT_TIMEOUT_S = 10    # TCP connect and every read of the camera's answers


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

    def __init__(self, cam: Camera) -> None:
        self.cam = cam
        self.sock = socket.create_connection((cam.host, cam.port), timeout=CONNECT_TIMEOUT_S)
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


def ffmpeg_samples(input_args: Sequence[str], data: bytes | None = None) -> list[int]:
    """What ffmpeg makes of the input (its arguments, e.g. ``["-i", "file.mp3"]``; ``data``: what it reads from
    ``pipe:0``) as 8 kHz mono samples, the backchannel's format. Blocking: a caller on an event loop runs it in a
    thread. Raises ``RuntimeError`` with ffmpeg's message when it fails."""
    done = subprocess.run(
        ["ffmpeg", "-loglevel", "error", *input_args, "-ar", str(SEND_RATE), "-ac", "1", "-f", "s16le", "-"],
        input=data, capture_output=True, check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({done.returncode}): {done.stderr.decode(errors='replace').strip()[:300]}")
    return list(struct.unpack(f"<{len(done.stdout) // 2}h", done.stdout))


def send(session: RtspSession, samples: Sequence[int]) -> float:
    """Plays the samples as RTP in real time (20 ms packets); returns the monotonic time of the first packet."""
    sequence, timestamp, ssrc = random.randrange(65536), random.randrange(2**32), random.randrange(2**32)
    padded = [*samples, *[0] * (-len(samples) % PACKET_SAMPLES)]
    started = time.monotonic()
    for number, offset in enumerate(range(0, len(padded), PACKET_SAMPLES)):
        payload = bytes(mulaw(sample) for sample in padded[offset:offset + PACKET_SAMPLES])
        header = struct.pack(">BBHII", 0x80, 0x80 if number == 0 else 0, sequence, timestamp, ssrc)
        packet = header + payload
        session.sock.sendall(b"$\x00" + struct.pack(">H", len(packet)) + packet)
        sequence = (sequence + 1) % 65536
        timestamp = (timestamp + PACKET_SAMPLES) % 2**32
        pause = started + (number + 1) * PACKET_SAMPLES / SEND_RATE - time.monotonic()
        if pause > 0:
            time.sleep(pause)
    return started


@dataclass(frozen=True)
class Spoken:
    """How one ``speak`` went: the time the backchannel took to open (DESCRIBE, SETUP, PLAY), the monotonic time of the
    first packet and how long sending took."""

    open_s: float
    started: float
    sent_s: float


def speak(cam: Camera, samples: Sequence[int]) -> Spoken:
    """One announcement: opens a backchannel session, sends the samples in real time, ends the session and closes the
    connection (one session per announcement). Blocking for as long as the samples last; a caller on an event loop runs
    it in a thread. A camera that cannot be reached, refuses the login or offers no backchannel raises
    (``OSError``, ``ConnectionError``, ``BackchannelError``)."""
    opening = time.monotonic()
    session = RtspSession(cam)
    stop = threading.Event()
    try:
        session.open_backchannel()
        open_s = time.monotonic() - opening
        threading.Thread(target=drain, args=(session.sock, stop), daemon=True).start()
        started = send(session, samples)
        sent_s = time.monotonic() - started
        session.teardown()
    finally:
        stop.set()
        session.close()
    return Spoken(open_s, started, sent_s)
