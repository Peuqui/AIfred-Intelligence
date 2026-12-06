"""What is said at the door, as the pieces of samples the camera's speaker takes: the TTS service's speech (48 kHz PCM)
converted to 8 kHz mono as it arrives, or a finished recording. The channel sends each piece as soon as it is there."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING

from ....lib.logging_utils import log_message
from ....lib.pcm_buffer import TTSBuffer
from ....lib.speech_synthesis import PCM_SAMPLE_RATE, start_speech_stream
from .backchannel import SEND_RATE, ffmpeg_command, ffmpeg_samples, unpacked
from .config import Tone, language, tone_file

if TYPE_CHECKING:
    from ....lib.envelope import OutboundMessage

# Reading the converted samples from ffmpeg: what is there, up to this much (a piece is as long as ffmpeg wrote it).
READ_BYTES = 16384

# One ffmpeg for the whole speech: a continuous conversion has no clicks where the TTS pieces meet. No probing of the
# input (the format is given): ffmpeg's default holds back every sample until its end or about 5 s of input (measured
# 05.12.2026: the first sample after 1.5 s, at the end of the input; with these options after 0.03 s).
STREAM_INPUT = ("-probesize", "32", "-analyzeduration", "0", "-f", "s16le", "-ar", str(PCM_SAMPLE_RATE), "-ac", "1", "-i", "pipe:0")


async def _feed(buffer: TTSBuffer, stdin: asyncio.StreamWriter) -> None:
    """The PCM the growing buffer delivers into ffmpeg until the reading is over (also a reading that broke off: what
    there is is converted), then the end of the input."""
    try:
        while True:
            chunk = buffer.next_chunk()
            if chunk:
                stdin.write(chunk)
                await stdin.drain()
            elif buffer.done:
                break
            else:
                await buffer.wait_for_data()
    except (BrokenPipeError, ConnectionResetError):
        pass     # ffmpeg is gone: the reader of its output says why (exit code and its message)
    finally:
        stdin.close()     # ffmpeg ends its output at the end of its input, also when the feeding failed


async def spoken_samples(outbound: OutboundMessage, label: str) -> AsyncGenerator[list[int]]:
    """The reply as 8 kHz mono samples, piece by piece while the TTS service is still making the rest, each part in its
    agent's voice. ``RuntimeError`` (at the first piece or later) when nothing can be spoken (the TTS service says why in
    the log), the conversion fails or the speech breaks off; what was delivered until then stands. Whoever stops
    reading must ``aclose`` the generator: that ends ffmpeg and drops the speech that is still being made."""
    started = time.monotonic()
    buffer = await start_speech_stream(
        outbound.parts, int(outbound.metadata.get("paragraph_pause_ms", 0)), language(), label,
        session_id=outbound.metadata.get("session_id"),
    )
    if buffer is None:
        raise RuntimeError("nothing spoken: the TTS service delivered no audio")
    first_audio_s = time.monotonic() - started
    process: asyncio.subprocess.Process | None = None
    feeder: asyncio.Task[None] | None = None
    errors: asyncio.Task[bytes] | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            *ffmpeg_command(STREAM_INPUT),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        feeder = asyncio.create_task(_feed(buffer, process.stdin), name=f"portal-feed-{label}")
        errors = asyncio.create_task(process.stderr.read())
        spoken = 0
        carry = b""
        while data := await process.stdout.read(READ_BYTES):
            carry += data
            usable = len(carry) // 2 * 2
            if usable:
                spoken += usable // 2
                yield unpacked(carry[:usable])
            carry = carry[usable:]
        await feeder
        tts_s = time.monotonic() - started
        if await process.wait() != 0:
            raise RuntimeError(f"ffmpeg failed ({process.returncode}): {(await errors).decode(errors='replace').strip()[:300]}")
        if buffer.failed:
            raise RuntimeError("the speech stream broke off (the TTS service's error is in the log): the rest is not said")
        log_message(
            f"[{label}] TTS: first audio after {first_audio_s:.2f} s, complete after {tts_s:.2f} s "
            f"({spoken / SEND_RATE:.1f} s of speech)",
        )
    finally:
        # Also what a cancellation or a closed generator leaves behind: the speech still being made, the feeder, ffmpeg.
        buffer.discard()
        for task in (feeder, errors):
            if task is not None:
                task.cancel()
        if process is not None:
            if process.returncode is None:
                process.kill()
            await process.wait()


def tone_samples(tone: Tone) -> list[int]:
    """The tone as 8 kHz mono samples, empty when it is switched off. Blocking (ffmpeg): a caller on an event loop runs it
    in a thread. A file that is gone is an error (``RuntimeError`` with ffmpeg's message), not silence."""
    path = tone_file(tone)
    return [] if path is None else ffmpeg_samples(["-i", str(path)])


async def with_tones(pieces: AsyncGenerator[list[int]], start: list[int], end: list[int]) -> AsyncGenerator[list[int]]:
    """``start``, the pieces, ``end``: the start tone is there at once (the door sounds while the speech is still being
    made), the end tone only after what was said in full; a failing speech raises without it. ``RuntimeError`` when the
    pieces bring nothing (a tone alone is no announcement). Closing this generator closes ``pieces``."""
    try:
        if start:
            yield start
        said = False
        async for piece in pieces:
            said = True
            yield piece
        if not said:
            raise RuntimeError("nothing spoken: there is no audio to say")
        if end:
            yield end
    finally:
        await pieces.aclose()


async def recorded_samples(wav_path: str) -> AsyncGenerator[list[int]]:
    """A finished recording as 8 kHz mono samples: one piece, all of it (a file is a stream that is complete at once)."""
    yield await asyncio.to_thread(ffmpeg_samples, ["-i", wav_path])
