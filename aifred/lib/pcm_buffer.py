"""PCM for a device with its own speaker: the format, silence, and the growing buffer speech is written into.

The core's speech output (``speech_synthesis``) fills a ``TTSBuffer``; the channel that owns the device pumps it out
chunk by chunk (``next_chunk``) and can pause at the cursor and go on from there without speaking the text again.
"""

from __future__ import annotations

import asyncio
import threading

# 48 kHz, mono, int16: the format of every stream to a speaker device (SSOT for duration arithmetic)
PCM_BYTES_PER_SEC = 96000
PCM_BYTES_PER_MS = PCM_BYTES_PER_SEC // 1000
# Size of every PCM frame to the device, for music as well as speech: ~666 ms at 48 kHz mono int16. Kept small
# because sending one frame must fit the channel's send timeout, and with the device's ring full each frame waits as
# long as it takes to play. Measured 06.10.2026 on an 80 s announcement: with 512 KB frames (5.3 s) the device
# tolerated only ~4.6 s of stutter, with 64 KB ~9 s.
PCM_CHUNK_BYTES = 64 * 1024
# Length of the silence a keep-alive marker of the TTS service becomes in the buffer: it keeps the stream to the
# device open while the next segment is missing (the service sets the markers, so the device's inactivity timeout
# never fires)
KEEPALIVE_SILENCE_MS = 20


def silence_pcm(duration_ms: int) -> bytes:
    """Real zero samples (never just pausing: the device ends a stream that gets no chunks)."""
    return bytes(PCM_BYTES_PER_MS * duration_ms)


KEEPALIVE_SILENCE = silence_pcm(KEEPALIVE_SILENCE_MS)


class TTSBuffer:
    """In-memory PCM buffer with a cursor for pause/resume in the middle of speech.

    The whole PCM is held here and pumped to the device chunk by chunk. On pause the cursor stays; on resume the
    pump goes on from the cursor — no new rendering.

    ``growing=True``: a growing buffer — a producer (``append``, ``close`` at the end) fills it while the pump is
    already sending. Producer and pump may run in different event loops/threads: everything here is thread-safe.
    """

    CHUNK_SIZE = PCM_CHUNK_BYTES

    def __init__(self, pcm_data: bytes = b"", *, growing: bool = False) -> None:
        self._pcm = bytearray(pcm_data)
        self._cursor = 0  # bytes already pumped
        self._closed = not growing
        self.failed = False  # the producer broke off: close the stream without the end tone
        # The producer task (speech streamed segment by segment); discard() cancels it
        self.producer: asyncio.Task[None] | None = None
        self._lock = threading.Lock()
        self._event = asyncio.Event()
        self._waiter_loop: asyncio.AbstractEventLoop | None = None

    @property
    def total_bytes(self) -> int:
        return len(self._pcm)

    @property
    def known_size(self) -> int | None:
        """The total size for the stream's start, ``None`` while the buffer is still growing."""
        return len(self._pcm) if self._closed else None

    @property
    def remaining_bytes(self) -> int:
        return len(self._pcm) - self._cursor

    @property
    def done(self) -> bool:
        return self._closed and self._cursor >= len(self._pcm)

    def next_chunk(self) -> bytes:
        """The next chunk, moving the cursor on (empty when nothing is there now — in a growing buffer maybe only
        for the moment)."""
        with self._lock:
            end = min(self._cursor + self.CHUNK_SIZE, len(self._pcm))
            chunk = bytes(self._pcm[self._cursor:end])
            self._cursor = end
            return chunk

    def append(self, pcm: bytes) -> None:
        with self._lock:
            self._pcm.extend(pcm)
        self._notify()

    def close(self, *, failed: bool = False) -> None:
        with self._lock:
            self._closed = True
            self.failed = self.failed or failed
        self._notify()

    async def wait_for_data(self) -> None:
        """Wait until there is data or the buffer is closed."""
        with self._lock:
            self._waiter_loop = asyncio.get_running_loop()
            if self._cursor < len(self._pcm) or self._closed:
                return
            self._event.clear()
        await self._event.wait()

    def discard(self) -> None:
        """Drop the buffer: cancel a producer that is still running (thread-safe)."""
        task = self.producer
        if task is not None and not task.done():
            task.get_loop().call_soon_threadsafe(task.cancel)

    def _notify(self) -> None:
        loop = self._waiter_loop
        if loop is not None:
            loop.call_soon_threadsafe(self._event.set)
