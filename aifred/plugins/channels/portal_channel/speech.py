"""What is said at the door: the text of a reply as the samples the camera's speaker takes (TTS, then 8 kHz mono)."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from ....lib.logging_utils import log_message
from ....lib.pcm_buffer import TTSBuffer
from ....lib.speech_synthesis import PCM_SAMPLE_RATE, start_speech_stream
from .backchannel import SEND_RATE, ffmpeg_samples
from .config import language

if TYPE_CHECKING:
    from ....lib.envelope import OutboundMessage


async def _whole_pcm(buffer: TTSBuffer) -> bytes:
    """What the growing buffer delivers until the reading is over. The backchannel is sent in real time, so the whole
    text is there before the first packet goes: a gap in the speaker would be heard."""
    pcm = bytearray()
    while True:
        chunk = buffer.next_chunk()
        if chunk:
            pcm.extend(chunk)
        elif buffer.done:
            break
        else:
            await buffer.wait_for_data()
    if buffer.failed:
        raise RuntimeError("the speech stream broke off (the TTS service's error is in the log): nothing is said")
    return bytes(pcm)


async def spoken_samples(outbound: OutboundMessage, label: str) -> list[int]:
    """The reply as 8 kHz mono samples, each part in its agent's voice. ``RuntimeError`` when nothing can be spoken
    (the TTS service says why in the log) or the conversion fails."""
    started = time.monotonic()
    buffer = await start_speech_stream(
        outbound.parts, int(outbound.metadata.get("paragraph_pause_ms", 0)), language(), label,
        session_id=outbound.metadata.get("session_id"),
    )
    if buffer is None:
        raise RuntimeError("nothing spoken: the TTS service delivered no audio")
    first_audio_s = time.monotonic() - started
    try:
        pcm = await _whole_pcm(buffer)
        tts_s = time.monotonic() - started
        samples = await asyncio.to_thread(
            ffmpeg_samples, ["-f", "s16le", "-ar", str(PCM_SAMPLE_RATE), "-ac", "1", "-i", "pipe:0"], pcm,
        )
    except BaseException:
        buffer.discard()
        raise
    log_message(
        f"[{label}] TTS: first audio after {first_audio_s:.2f} s, complete after {tts_s:.2f} s "
        f"({len(samples) / SEND_RATE:.1f} s of speech)",
    )
    return samples
