"""Utterances in the stream of a microphone: pure logic, no input and no output.

``UtteranceDetector.feed`` takes the 20 ms pieces one after the other and returns an ``Utterance`` when one is over.
The level of a piece is its RMS in dBFS, smoothed over ``smoothing_s``; the background is a low quantile of the
levels of the last seconds while nobody speaks. An utterance begins when the level stays ``start_db`` above the
background for ``start_min_s`` (the pieces just before that belong to it), it ends after the end silence below
background + ``end_db`` or at ``max_s``. The values are ``DetectorSettings``, which ``from_form`` reads from the form; the
detector itself reads no configuration. Where the defaults come from: ``config.py``.
"""

from __future__ import annotations

import math
from array import array
from collections import deque
from dataclasses import dataclass
from typing import Literal

from .config import (
    END_DB,
    END_SILENCE_MS,
    MIC_CHUNK_S,
    MIC_RATE,
    NOISE_PERCENT,
    NOISE_WARMUP_S,
    NOISE_WINDOW_S,
    SILENCE_DBFS,
    SMOOTHING_MS,
    START_DB,
    START_MIN_MS,
    UTTERANCE_LEAD_MS,
    UTTERANCE_MAX_S,
    setting,
    setting_seconds,
)
from .microphone import Piece

FULL_SCALE = 32768.0     # what a 16-bit sample is measured against: dBFS is the format's, not a setting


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
class DetectorSettings:
    """What the detector works with, in the units it counts in (seconds, dB, the quantile as a fraction)."""

    start_db: float
    start_min_s: float
    end_db: float
    end_silence_s: float
    lead_s: float
    max_s: float
    noise_window_s: float
    noise_quantile: float
    noise_warmup_s: float
    smoothing_s: float

    @classmethod
    def from_form(cls) -> DetectorSettings:
        """The values of the form as they are now (read when a microphone opens, so a change applies from the next
        conversation)."""
        return cls(
            start_db=setting(START_DB), start_min_s=setting_seconds(START_MIN_MS), end_db=setting(END_DB),
            end_silence_s=setting_seconds(END_SILENCE_MS), lead_s=setting_seconds(UTTERANCE_LEAD_MS), max_s=setting_seconds(UTTERANCE_MAX_S),
            noise_window_s=setting_seconds(NOISE_WINDOW_S), noise_quantile=setting(NOISE_PERCENT) / 100,
            noise_warmup_s=setting_seconds(NOISE_WARMUP_S), smoothing_s=setting_seconds(SMOOTHING_MS),
        )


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
    """Finds utterances in a stream of pieces. One detector per microphone, with the ``DetectorSettings`` it was opened
    with; ``reset`` after a gap in the stream."""

    def __init__(self, settings: DetectorSettings) -> None:
        self._settings = settings
        self._smoothing_len = _pieces_of(settings.smoothing_s)
        self._start_len = _pieces_of(settings.start_min_s)
        self._end_len = _pieces_of(settings.end_silence_s)
        self._max_len = _pieces_of(settings.max_s)
        self._warmup_len = _pieces_of(settings.noise_warmup_s)
        # Levels of the background: kept over a reset (the stream's background does not change because it was cut).
        self._background: deque[float] = deque(maxlen=_pieces_of(settings.noise_window_s))
        self._powers: deque[float] = deque(maxlen=self._smoothing_len)
        self._recent: deque[Piece] = deque(maxlen=_pieces_of(settings.lead_s) + self._start_len)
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
        """The background level now (``None`` before ``noise_warmup_s`` of it has been seen)."""
        if len(self._background) < self._warmup_len:
            return None
        ordered = sorted(self._background)
        return ordered[int(self._settings.noise_quantile * (len(ordered) - 1))]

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
        self._loud_run = self._loud_run + 1 if level > floor + self._settings.start_db else 0
        if self._loud_run >= self._start_len:
            self._active = list(self._recent)         # the lead and the run that proved it
            self._active_floor = floor                # the background does not follow the speech
            self._peak = level
            self._loud_run = self._quiet_run = 0

    def _follow(self, piece: Piece, level: float) -> Utterance | None:
        assert self._active is not None
        self._active.append(piece)
        self._peak = max(self._peak, level)
        self._quiet_run = self._quiet_run + 1 if level < self._active_floor + self._settings.end_db else 0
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
