"""The RTSP session of a door camera without a camera, for the Portal tests of sending: it records how an announcement uses
it (``events``) and every packet written to the socket (``sent``); the sending itself (``backchannel.send``) is the real one,
in real time."""

from __future__ import annotations

import socket
import struct
from typing import TYPE_CHECKING

import pytest

from aifred.plugins.channels.portal_channel import backchannel

if TYPE_CHECKING:
    _SessionBase = backchannel.RtspSession
else:
    _SessionBase = object

SILENT_PAYLOAD = bytes([backchannel.mulaw(0)]) * backchannel.PACKET_SAMPLES     # the payload of a packet of silence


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

    opened: list[FakeSession] = []

    def __init__(self, cam: backchannel.Camera, connect_timeout_s: float) -> None:
        self.cam = cam
        self.connect_timeout_s = connect_timeout_s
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

    @property
    def payloads(self) -> list[bytes]:
        """The G.711 payload of every RTP packet written so far."""
        return [framed[16:] for framed in self.recorder.sent]

    @property
    def sequences(self) -> list[int]:
        """The RTP sequence number of every packet written so far."""
        return [struct.unpack(">H", framed[6:8])[0] for framed in self.recorder.sent]

    @property
    def speech_packets(self) -> int:
        """How many of the packets written so far carry sound (the tests send sound that is never digital silence)."""
        return sum(payload != SILENT_PAYLOAD for payload in self.payloads)


def install_session(monkeypatch: pytest.MonkeyPatch) -> list[FakeSession]:
    """``backchannel.speak`` opens a ``FakeSession``; returns the sessions it opened."""
    FakeSession.opened = []
    monkeypatch.setattr(backchannel, "RtspSession", FakeSession)
    return FakeSession.opened
