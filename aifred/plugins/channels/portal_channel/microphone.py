"""The microphone of a door camera as a stream of 20 ms pieces (the one place; the channel's listening and the test script
use it).

The microphone is the audio track of an RTSP stream of the camera (AAC, 16 kHz in every stream of the TrackMix). ffmpeg
reads it and writes 16 kHz mono 16-bit samples to a pipe; a thread cuts the pipe into pieces of ``MIC_CHUNK_S`` and hands
each one, with the monotonic time it arrived, to the caller's ``on_piece`` (called in that thread: a caller on an
event loop passes ``loop.call_soon_threadsafe``). The camera's login stands in the URL of ffmpeg and is visible in the
process list of this machine while the microphone is open.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from ....lib.logging_utils import log_exception, log_message
from .backchannel import Camera
from .config import MIC_CHUNK_BYTES, MIC_RATE, MIC_STDERR_LINES

CLOSE_WAIT_S = 5      # how long ffmpeg and the threads get to end after the close before they are forced


@dataclass(frozen=True)
class Piece:
    """``MIC_CHUNK_S`` of the microphone: 16-bit mono samples and the monotonic time they arrived."""

    arrived: float
    pcm: bytes


def command(cam: Camera) -> list[str]:
    """ffmpeg's command line: the camera's microphone as 16 kHz mono s16le on its standard output."""
    return [
        "ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", cam.url_with_login(cam.mic_path),
        "-vn", "-ac", "1", "-ar", str(MIC_RATE), "-f", "s16le", "-",
    ]


class Microphone:
    """An open microphone: ffmpeg and two threads (the samples, ffmpeg's error output) until ``close``.

    ``on_piece`` gets every piece in the reader thread. ``on_end`` is called once, in that thread, when the stream ends
    without ``close`` (the camera dropped it, ffmpeg failed, ``on_piece`` raised), with the reason."""

    def __init__(self, cam: Camera, on_piece: Callable[[Piece], None], on_end: Callable[[str], None] | None = None) -> None:
        self._on_piece = on_piece
        self._on_end = on_end
        self._closing = False
        self._received = False
        self._settled = threading.Event()         # the first piece came, or the stream ended before it
        self._failure = ""
        self._stderr_tail: deque[str] = deque(maxlen=MIC_STDERR_LINES)
        self.process = subprocess.Popen(
            command(cam), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self._reader = threading.Thread(target=self._read, name="portal-microphone", daemon=True)
        self._error_reader = threading.Thread(target=self._read_errors, name="portal-microphone-errors", daemon=True)
        self._error_reader.start()
        self._reader.start()

    # ── threads ───────────────────────────────────────────────

    def _read(self) -> None:
        stdout = self.process.stdout
        assert stdout is not None
        try:
            # A piece shorter than the others is the end of the stream: it is not delivered.
            while len(chunk := stdout.read(MIC_CHUNK_BYTES)) == MIC_CHUNK_BYTES:
                self._received = True
                self._settled.set()
                self._on_piece(Piece(time.monotonic(), chunk))
        except Exception as error:  # noqa: BLE001 — thread boundary: nobody awaits this thread, the cause must reach the log
            log_exception("Portal microphone: reading the samples failed", error)
            self._failure = f"reading the samples failed: {error!r}"
            self.process.terminate()      # nobody takes the samples any more
        finally:
            self._settled.set()
        if self._closing:
            return
        # Not closed by us: the stream is gone. ffmpeg's own words say why (login refused, camera unreachable).
        try:
            returncode: int | None = self.process.wait(CLOSE_WAIT_S)
        except subprocess.TimeoutExpired:
            returncode = None
        reason = self._failure or f"ffmpeg ended (code {returncode if returncode is not None else 'still running'})"
        self._error_reader.join(CLOSE_WAIT_S)
        tail = "; ".join(self._stderr_tail)
        reason = f"{reason}: {tail}" if tail else reason
        log_message(f"Portal microphone: the stream ended without a close: {reason}", "warning")
        if self._on_end is not None:
            self._on_end(reason)

    def _read_errors(self) -> None:
        stderr = self.process.stderr
        assert stderr is not None
        for line in stderr:
            self._stderr_tail.append(line.decode(errors="replace").rstrip())

    # ── use ───────────────────────────────────────────────────

    def wait_for_first_piece(self, timeout_s: float) -> None:
        """Blocks until the stream's first sound is there. ``RuntimeError`` with ffmpeg's words when the stream ends or
        stays silent for ``timeout_s`` (blocking: a caller on an event loop runs it in a thread)."""
        self._settled.wait(timeout_s)
        if not self._received:
            self._error_reader.join(0.5)         # ffmpeg's message may be a moment behind the end of the stream
            tail = "; ".join(self._stderr_tail)
            raise RuntimeError(f"The microphone delivers nothing: {tail[:300] or self._failure or 'no answer from the camera'}")

    def close(self) -> None:
        """Ends ffmpeg and both threads. What does not end in ``CLOSE_WAIT_S`` is forced and logged."""
        self._closing = True
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(CLOSE_WAIT_S)
        except subprocess.TimeoutExpired:
            log_message(f"Portal microphone: ffmpeg did not end {CLOSE_WAIT_S} s after terminate, killed", "warning")
            self.process.kill()
            self.process.wait()
        for thread in (self._reader, self._error_reader):
            thread.join(CLOSE_WAIT_S)
            if thread.is_alive():
                log_message(f"Portal microphone: thread {thread.name} did not end {CLOSE_WAIT_S} s after the close", "warning")
        for pipe in (self.process.stdout, self.process.stderr):
            if pipe is not None:
                pipe.close()
