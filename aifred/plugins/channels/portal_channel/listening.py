"""Listening at a door: its microphone opened, what a visitor says as text.

``Listening`` opens the microphone of a door camera (``microphone.py``), cuts its stream into utterances
(``utterances.py``) and gives each one to the speech recognition (``transcribe_audio_auto``, the service AIfred asks for
every transcription), one after the other: ``next_utterance`` returns the text of the next utterance with the times
that matter (end of the speech recognised, text there). Nothing is answered here and nobody is called; what to do with
the text is the caller's business.

Half duplex: the door's own speaker comes back into its microphone loudly. While the door speaks (``Speaking``, which
the channel keeps per door in the one place ``_say_at_door``) every piece that arrives is discarded and an utterance
in progress is dropped.
"""

from __future__ import annotations

import asyncio
import tempfile
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Self

from ....lib.logging_utils import log_message
from .backchannel import Camera
from .config import MIC_RATE, MIC_TIMEOUT_S, language, setting_seconds
from .microphone import Microphone, Piece
from .utterances import DetectorSettings, Utterance, UtteranceDetector

if TYPE_CHECKING:
    from ....lib.audio_processing import Transcription


@dataclass(frozen=True)
class Speaking:
    """The door speaks from ``start`` to ``until`` (monotonic times; ``until`` is infinite while it is still sending).
    The microphone is deaf for pieces that arrived in between."""

    start: float
    until: float

    def covers(self, arrived: float) -> bool:
        return self.start <= arrived < self.until


@dataclass(frozen=True)
class Heard:
    """What a visitor said: the text, the utterance it comes from, how long the speech recognition took (``stt_s``,
    the whole call including the WAV file; ``device`` is where the service did it) and the monotonic time the text was
    there. ``delay_s`` is the time from the recognised end of the speech to the text."""

    text: str
    utterance: Utterance
    stt_s: float
    device: str
    text_at: float

    @property
    def delay_s(self) -> float:
        return self.text_at - self.utterance.ended


def transcribe_utterance(utterance: Utterance, language_code: str) -> Transcription:
    """The service's transcription of the utterance as a temporary WAV file (blocking: run it in a thread)."""
    from ....lib.audio_processing import transcribe_audio_auto

    with tempfile.NamedTemporaryFile(suffix=".wav") as file:
        with wave.open(file.name, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(MIC_RATE)
            out.writeframes(utterance.pcm)
        return transcribe_audio_auto(file.name, language_code, log_result=False)


class Listening:
    """The open microphone of one door. Use it as ``async with``; the caller asks ``next_utterance`` again and again.

    The microphone is open only inside the ``async with``, only because someone asked for it (a conversation, a
    request to listen in, the test script), and is closed when the block is left, by the end, by an error or by a
    cancellation: ffmpeg is ended and its threads are joined. Nothing opens it by itself, not even the channel's start.

    ``speaking`` says when the door speaks (see ``Speaking``); the channel gives the one marker of the door."""

    def __init__(self, room: str, camera: Camera, speaking: Callable[[], Speaking | None]) -> None:
        self.room = room
        self._label = f"Portal {room}"
        self._camera = camera
        self._speaking = speaking
        self._detector: UtteranceDetector | None = None      # made when the microphone opens, from the form as it is then
        self._queue: asyncio.Queue[Piece | None] = asyncio.Queue()      # None: the stream ended, see ``_ended``
        self._ended = ""
        self._microphone: Microphone | None = None

    async def __aenter__(self) -> Self:
        await self.open()
        return self

    async def __aexit__(
        self, error_type: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None,
    ) -> None:
        await self.close()

    async def open(self) -> None:
        """Opens the microphone and waits for its first sound; raises (``RuntimeError`` with ffmpeg's words, ``OSError``
        without ffmpeg) when the stream does not come. The settings of the form (the detection, the time to wait for the
        first sound) are read here: a change applies from the next opening."""
        self._detector = UtteranceDetector(DetectorSettings.from_form())
        loop = asyncio.get_running_loop()
        queue = self._queue

        def deliver(piece: Piece) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, piece)

        def stream_ended(reason: str) -> None:
            self._ended = reason
            loop.call_soon_threadsafe(queue.put_nowait, None)

        started = time.monotonic()
        # Started here, not in a thread: a cancellation must never leave ffmpeg running that nobody holds (starting a
        # process does not wait for anything).
        microphone = Microphone(self._camera, deliver, stream_ended)
        try:
            await asyncio.to_thread(microphone.wait_for_first_piece, setting_seconds(MIC_TIMEOUT_S))
        except BaseException:
            microphone.close()
            raise
        self._microphone = microphone
        log_message(f"[{self._label}] microphone open: first sound after {(time.monotonic() - started) * 1000:.0f} ms")

    async def close(self) -> None:
        if self._microphone is not None:
            await asyncio.to_thread(self._microphone.close)
            self._microphone = None
            log_message(f"[{self._label}] microphone closed")

    async def next_utterance(self, timeout_s: float | None = None) -> Heard | None:
        """The next thing a visitor said as text; ``None`` when ``timeout_s`` passes first (``None``: no limit). An
        utterance the speech recognition finds nothing in is logged and does not count. ``RuntimeError`` when the
        stream ended without a close."""
        loop = asyncio.get_running_loop()
        deadline = None if timeout_s is None else loop.time() + timeout_s
        while True:
            remaining = None if deadline is None else max(deadline - loop.time(), 0.0)
            try:
                item = await asyncio.wait_for(self._queue.get(), remaining)
            except TimeoutError:
                return None
            if item is None:
                raise RuntimeError(f"The microphone of {self.room} ended: {self._ended}")
            utterance = self._detect(item)
            if utterance is None:
                continue
            if (heard := await self._to_text(utterance)) is not None:
                return heard

    def _detect(self, piece: Piece) -> Utterance | None:
        assert self._detector is not None      # ``next_utterance`` is for an open microphone
        speaking = self._speaking()
        if speaking is not None and speaking.covers(piece.arrived):
            self._detector.reset()          # the echo of the door's own voice; nothing begun before it counts
            return None
        return self._detector.feed(piece)

    async def _to_text(self, utterance: Utterance) -> Heard | None:
        log_message(
            f"[{self._label}] utterance of {utterance.duration_s:.1f} s peaking at {utterance.peak_db:.1f} dBFS "
            f"(background {utterance.floor_db:.1f} dBFS), ended by {utterance.reason}",
        )
        started = time.monotonic()
        transcription = await asyncio.to_thread(transcribe_utterance, utterance, language())
        text_at = time.monotonic()
        text = transcription.text.strip()
        log_message(
            f"[{self._label}] speech recognition: {text_at - started:.2f} s on {transcription.device}, "
            f"{len(text)} characters" + ("" if text else " (nothing recognised: not counted)"),
        )
        if not text:
            return None
        return Heard(text, utterance, text_at - started, transcription.device, text_at)
