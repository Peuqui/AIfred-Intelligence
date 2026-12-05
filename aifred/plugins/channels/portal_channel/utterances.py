"""Utterances in the stream of a microphone: pure logic, no input and no output.

``UtteranceDetector.feed`` takes the 20 ms pieces one after the other and returns an ``Utterance`` when one is over.
The level of a piece is its RMS in dBFS, smoothed over ``LEVEL_SMOOTHING_S``; the background is a low quantile of the
levels of the last seconds while nobody speaks. An utterance begins when the level stays ``UTTERANCE_START_DB`` above the
background for ``UTTERANCE_START_MIN_S`` (the pieces just before that belong to it), it ends after
the end silence (``config.end_silence_s``) below background + ``UTTERANCE_END_DB`` or at ``UTTERANCE_MAX_S``. The values and where they
come from: ``config.py``.
"""

from __future__ import annotations

import math
from array import array
from collections import deque
from dataclasses import dataclass
from typing import Literal

from .config import (
    LEVEL_SMOOTHING_S,
    MIC_CHUNK_S,
    MIC_RATE,
    NOISE_QUANTILE,
    NOISE_WARMUP_S,
    NOISE_WINDOW_S,
    SILENCE_DBFS,
    UTTERANCE_END_DB,
    UTTERANCE_LEAD_S,
    UTTERANCE_MAX_S,
    UTTERANCE_START_DB,
    UTTERANCE_START_MIN_S,
)
from .microphone import Piece

FULL_SCALE = 32768.0


def _pieces_of(seconds: float) -> int:
    return max(1, round(seconds / MIC_CHUNK_S))


def mean_square(pcm: bytes) -> float:
    """The mean of the squared samples, in units of full scale squared (0.0 for no samples)."""
    samples = array("h")
    samples.frombytes(pcm[:len(pcm) // 2 * 2])
    if not samples:
        return 0.0
    return sum(sample * sample for sample in samples) / len(samples) / (FULL_SCALE * FULL_SCALE)


def to_dbfs(power: float) -> float:
    """A mean square as level in dBFS; digital silence is ``SILENCE_DBFS``."""
    return max(10 * math.log10(power), SILENCE_DBFS) if power > 0 else SILENCE_DBFS


@dataclass(frozen=True)
class Utterance:
    """What was said between two silences. ``pcm`` is 16 kHz mono 16-bit with the lead before and the silence after;
    ``started`` and ``ended`` are the monotonic arrival times of its first piece and of the piece that closed it (so
    ``ended`` is when the end of the speech was recognised, the end silence after the last word)."""

    pcm: bytes
    started: float
    ended: float
    peak_db: float        # the loudest level (smoothed) in it
    floor_db: float       # the background it was measured against
    reason: Literal["silence", "max_duration"]

    @property
    def duration_s(self) -> float:
        return len(self.pcm) / 2 / MIC_RATE


class UtteranceDetector:
    """Finds utterances in a stream of pieces. One detector per microphone; ``reset`` after a gap in the stream.
    ``end_silence_s``: how long it is quiet after speech before the utterance is over."""

    def __init__(self, end_silence_s: float) -> None:
        self._smoothing_len = _pieces_of(LEVEL_SMOOTHING_S)
        self._start_len = _pieces_of(UTTERANCE_START_MIN_S)
        self._end_len = _pieces_of(end_silence_s)
        self._max_len = _pieces_of(UTTERANCE_MAX_S)
        self._warmup_len = _pieces_of(NOISE_WARMUP_S)
        # Levels of the background: kept over a reset (the stream's background does not change because it was cut).
        self._background: deque[float] = deque(maxlen=_pieces_of(NOISE_WINDOW_S))
        self._powers: deque[float] = deque(maxlen=self._smoothing_len)
        self._recent: deque[Piece] = deque(maxlen=_pieces_of(UTTERANCE_LEAD_S) + self._start_len)
        self._loud_run = 0
        self._quiet_run = 0
        self._active: list[Piece] | None = None
        self._active_floor = SILENCE_DBFS
        self._peak = SILENCE_DBFS

    def reset(self) -> None:
        """Forgets the utterance in progress, the pieces before it and the smoothing; the background stays."""
        self._powers.clear()
        self._recent.clear()
        self._loud_run = self._quiet_run = 0
        self._active = None

    @property
    def floor_db(self) -> float | None:
        """The background level now (``None`` before ``NOISE_WARMUP_S`` of it has been seen)."""
        if len(self._background) < self._warmup_len:
            return None
        ordered = sorted(self._background)
        return ordered[int(NOISE_QUANTILE * (len(ordered) - 1))]

    def feed(self, piece: Piece) -> Utterance | None:
        """The next piece. The utterance it completes, if any."""
        self._powers.append(mean_square(piece.pcm))
        level = to_dbfs(sum(self._powers) / len(self._powers))
        self._recent.append(piece)
        if self._active is None:
            self._look_for_start(level)
            return None
        return self._follow(piece, level)

    def _look_for_start(self, level: float) -> None:
        floor = self.floor_db        # before this piece joins it: a rising edge must not lift its own threshold
        self._background.append(level)
        if floor is None:
            return
        self._loud_run = self._loud_run + 1 if level > floor + UTTERANCE_START_DB else 0
        if self._loud_run >= self._start_len:
            self._active = list(self._recent)         # the lead and the run that proved it
            self._active_floor = floor                # the background does not follow the speech
            self._peak = level
            self._loud_run = self._quiet_run = 0

    def _follow(self, piece: Piece, level: float) -> Utterance | None:
        assert self._active is not None
        self._active.append(piece)
        self._peak = max(self._peak, level)
        self._quiet_run = self._quiet_run + 1 if level < self._active_floor + UTTERANCE_END_DB else 0
        if self._quiet_run >= self._end_len:
            return self._finish("silence")
        if len(self._active) >= self._max_len:
            return self._finish("max_duration")
        return None

    def _finish(self, reason: Literal["silence", "max_duration"]) -> Utterance:
        assert self._active is not None
        pieces, floor = self._active, self._active_floor
        self._active = None
        self._quiet_run = 0
        self._recent.clear()          # the pieces of the utterance are not the lead of the next one
        pcm = b"".join(piece.pcm for piece in pieces)
        return Utterance(pcm, pieces[0].arrived, pieces[-1].arrived, self._peak, floor, reason)
