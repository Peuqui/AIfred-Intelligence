"""Sound and a microphone for the Portal listening tests: pieces of a given level, and a stand-in for ``Microphone`` that
delivers a script of them (no camera, no ffmpeg), and a stand-in for the speech recognition."""

from __future__ import annotations

import subprocess
import sys
import wave
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from aifred.lib import audio_processing
from aifred.lib.credential_broker import broker
from aifred.plugins.channels.portal_channel import config, listening, microphone
from aifred.plugins.channels.portal_channel.backchannel import Camera
from aifred.plugins.channels.portal_channel.config import MIC_CHUNK_BYTES, MIC_CHUNK_S
from aifred.plugins.channels.portal_channel.microphone import Piece
from aifred.plugins.channels.portal_channel.utterances import DetectorSettings

if TYPE_CHECKING:
    _MicrophoneBase = listening.Microphone
else:
    _MicrophoneBase = object

FULL_SCALE = 32768
# The end silence of the tests' utterances (the form's default, 3 s, would only lengthen the scripted streams): set as
# the form's field by ``short_end_silence``, given to a detector of its own through ``DETECTOR``.
END_SILENCE_S = 0.8
# What the detection tests were written with, explicitly (the values of the form's defaults, but the shorter end silence):
# the tests of the detector hand them to a detector, never reading the form.
DETECTOR = DetectorSettings(
    start_db=12.0, start_min_s=0.2, end_db=6.0, end_silence_s=END_SILENCE_S, lead_s=0.3, max_s=30.0,
    noise_window_s=5.0, noise_quantile=0.2, noise_warmup_s=1.0, smoothing_s=0.1,
)


def use_setting(monkeypatch: pytest.MonkeyPatch, key: str, value: float) -> None:
    """The form's field ``key`` (a ``config.SETTINGS`` key) with ``value``, in the unit of the field, as the form saves it
    into the environment."""
    monkeypatch.setenv(broker.get_env_key(config.SERVICE, key), format(value, "g"))


def short_end_silence(monkeypatch: pytest.MonkeyPatch) -> None:
    use_setting(monkeypatch, config.END_SILENCE_MS, round(END_SILENCE_S * 1000))


def pcm_at(db: float) -> bytes:
    """One piece of a square wave whose RMS is ``db`` dBFS (a square wave of amplitude A has the RMS A)."""
    amplitude = min(round(FULL_SCALE * 10 ** (db / 20)), FULL_SCALE - 1)
    samples = MIC_CHUNK_BYTES // 2
    return b"".join((amplitude if index % 2 == 0 else -amplitude).to_bytes(2, "little", signed=True) for index in range(samples))


def stream(segments: list[tuple[float, float]], start: float = 0.0) -> list[Piece]:
    """The pieces of ``(level in dBFS, seconds)`` one after the other; piece n arrives at ``start`` + n pieces."""
    pieces: list[Piece] = []
    for db, seconds in segments:
        pcm = pcm_at(db)
        for _ in range(round(seconds / MIC_CHUNK_S)):
            pieces.append(Piece(start + len(pieces) * MIC_CHUNK_S, pcm))
    return pieces


class FakeMicrophone(_MicrophoneBase):
    """The microphone of a camera that delivers ``script`` as soon as it is opened (from the thread that opens it, as the
    real one delivers from its reader thread), or fails to open with ``failure``."""

    script: list[Piece] = []
    failure: str | None = None
    opened: list[FakeMicrophone] = []

    def __init__(self, cam: Camera, on_piece: Callable[[Piece], None], on_end: Callable[[str], None] | None = None) -> None:
        self.camera = cam
        self.on_piece = on_piece
        self.on_end = on_end
        self.closed = False
        self.waited_s: float | None = None          # how long opening waited for the first sound
        FakeMicrophone.opened.append(self)
        for piece in FakeMicrophone.script:
            on_piece(piece)

    def wait_for_first_piece(self, timeout_s: float) -> None:
        self.waited_s = timeout_s
        if FakeMicrophone.failure is not None:
            raise RuntimeError(f"The microphone delivers nothing: {FakeMicrophone.failure}")

    def close(self) -> None:
        self.closed = True


def install_microphone(monkeypatch: pytest.MonkeyPatch, script: list[Piece], failure: str | None = None) -> list[FakeMicrophone]:
    """``Listening`` opens ``FakeMicrophone`` with ``script``; returns the microphones it opened."""
    FakeMicrophone.script, FakeMicrophone.failure, FakeMicrophone.opened = script, failure, []
    monkeypatch.setattr(listening, "Microphone", FakeMicrophone)
    return FakeMicrophone.opened


class FakeRecognition:
    """The speech recognition as ``transcribe_audio_auto``: answers the texts of ``answers`` one after the other, keeps
    what it was asked (the WAV file as it was when it was asked: a temporary file is gone afterwards)."""

    def __init__(self, answers: list[str]) -> None:
        self.answers = list(answers)
        self.asked: list[dict[str, object]] = []

    def __call__(self, audio_path: str, language: str = "de", log_result: bool = True, **options: object) -> audio_processing.Transcription:
        with wave.open(audio_path, "rb") as file:
            self.asked.append({
                "language": language, "log_result": log_result, "suffix": Path(audio_path).suffix, "channels": file.getnchannels(),
                "width": file.getsampwidth(), "rate": file.getframerate(), "frames": file.readframes(file.getnframes()),
            })
        return audio_processing.Transcription(self.answers.pop(0), 0.4, "cpu")


def install_recognition(monkeypatch: pytest.MonkeyPatch, *answers: str) -> FakeRecognition:
    recognition = FakeRecognition(list(answers))
    monkeypatch.setattr(audio_processing, "transcribe_audio_auto", recognition)
    return recognition


PIECE = b"\x01\x00" * (MIC_CHUNK_BYTES // 2)


def install_stand_in_ffmpeg(monkeypatch: pytest.MonkeyPatch, body: str) -> list[subprocess.Popen[bytes]]:
    """The real ``Microphone`` with a Python process as ffmpeg (its program is ``body``, which can use sys, time, signal);
    returns the processes it started, to see which of them still run."""
    started: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def recording_popen(argv: list[str], **options: Any) -> subprocess.Popen[bytes]:
        process = real_popen(argv, **options)
        if argv[0] == sys.executable:        # the microphone's stand-in; the ffmpeg of a spoken text is not its business
            started.append(process)
        return process

    program = "import sys, time, signal\n" + body
    monkeypatch.setattr(microphone, "command", lambda cam: [sys.executable, "-c", program])
    monkeypatch.setattr(microphone.subprocess, "Popen", recording_popen)
    return started
