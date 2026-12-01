"""Dictation and audio files on the server: a recording becomes text, independent of the request that
brought it (a locked phone or a closed tab ends nothing).

``accept`` checks the upload and starts a job on the server's loop. The job estimates the time,
asks the user when it will take long (``dictation_question``, answered with ``answer``), transcribes
through the STT service (device ``auto``: the service picks) and hands the text on as the browser's
dictation did:

- a long transcript → a file in the documents and a bubble with its link,
- an audio file → a bubble with the transcript,
- a dictation → straight to the AI as a turn, or into the input field (``dictation_text``) when
  ``show_transcription`` is on or the text holds a mail address or a URL STT likely got wrong
  (``hand_on``; the browser's own recognition hands its text on the same way).

Every job ends with ``dictation_finished``; a message for the user comes as ``notice``.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

from . import session_events
from .debug_bus import debug, session_scope
from .logging_utils import log_exception
from .user_error import Invalid

AUDIO_EXTENSIONS = (".wav", ".mp3", ".m4a", ".ogg", ".flac", ".webm")

# Structured data STT likely gets wrong: Whisper often writes "@" as "at" and "." as "punkt"/"dot".
_STRUCTURED_DATA_RE = re.compile(
    r"@"                                    # email: literal @
    r"|\bat\b.*\b(?:punkt|dot)\b"           # email: "at ... punkt/dot" (STT transcription)
    r"|www\s*\.\s*"                         # URL: www. (with possible spaces)
    r"|www\s+punkt\s+"                      # URL: "www punkt" (STT)
    r"|\.\s*(?:com|de|org|net|io|edu)\b"    # URL: .com, .de etc.
    r"|\bpunkt\s*(?:com|de|org|net|io|edu)\b"  # URL: "punkt de" (STT)
    r"|https?\s*:\s*/\s*/"                  # URL: http(s)://
)


def needs_review(text: str) -> bool:
    """Does the transcript hold a mail address or a URL the user should check before it is sent?"""
    return bool(_STRUCTURED_DATA_RE.search(text.lower()))


class DictationRejected(Invalid):
    """The upload cannot be transcribed."""


@dataclass
class DictationJob:
    id: str
    session_id: str
    source: str          # "mic" (dictation) or "file" (audio file)
    filename: str
    path: Path           # the upload as a temporary file, deleted when the job ends
    size_display: str
    lang: str            # the interface's language
    answer: asyncio.Future[bool] | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)


_jobs: dict[str, DictationJob] = {}


async def accept(job_id: str, session_id: str, filename: str, upload: BinaryIO, source: str, lang: str) -> DictationJob:
    """Check the upload and start its job. The client names the job (a UUID) before it uploads: its
    question or its text may reach the client's event stream before the upload's answer does.

    ``upload`` is the file object the web framework already spooled (memory up to 1 MB, a temporary file
    beyond): the size is read from it and the content is copied block by block, so a recording of
    hundreds of MB never sits in memory as ``bytes``.

    Raises:
        DictationRejected: unknown audio format, a file above AUDIO_UPLOAD_MAX_MB, or a job id that
            is no UUID or is taken.
    """
    from .config import AUDIO_UPLOAD_MAX_MB
    from .formatting import format_number

    try:
        job_id = uuid.UUID(job_id).hex
    except ValueError as error:
        raise DictationRejected("not_a_dictation_id", job=job_id) from error
    if job_id in _jobs:
        raise DictationRejected("dictation_running")
    extension = os.path.splitext(filename)[1].lower()
    if extension not in AUDIO_EXTENSIONS:
        raise DictationRejected("dictation_format", ext=extension or "–", allowed=", ".join(AUDIO_EXTENSIONS))
    size = upload.seek(0, os.SEEK_END)
    upload.seek(0)
    size_mb = size / (1024 * 1024)
    if size_mb > AUDIO_UPLOAD_MAX_MB:
        raise DictationRejected("dictation_too_large", size=format_number(size_mb, 1),
                                limit=format_number(AUDIO_UPLOAD_MAX_MB, 0))
    path = await asyncio.to_thread(_store_upload, upload, extension)
    size_display = f"{format_number(size / 1024, 0)} KB" if size_mb < 1 else f"{format_number(size_mb, 1)} MB"
    job = DictationJob(job_id, session_id, source, filename, path, size_display, lang)
    _jobs[job.id] = job
    job.task = asyncio.create_task(_run(job), name=f"dictation-{session_id[:8]}")
    return job


def _store_upload(upload: BinaryIO, extension: str) -> Path:
    """The upload as a temporary file (off the event loop: a recording can be large)."""
    with tempfile.NamedTemporaryFile(suffix=extension, delete=False) as stored:
        shutil.copyfileobj(upload, stored)
    return Path(stored.name)


def answer(session_id: str, job_id: str, yes: bool) -> bool:
    """The user's answer to the job's question; False when the job asks nothing (or is not the session's)."""
    job = _jobs.get(job_id)
    if job is None or job.session_id != session_id or job.answer is None or job.answer.done():
        return False
    job.answer.set_result(yes)
    return True


def _notice(job: DictationJob, level: str, text: str) -> None:
    session_events.publish(job.session_id, "notice", {"level": level, "text": text})


async def _ask(job: DictationJob, kind: str, question: str) -> bool:
    """Ask the session's clients and wait for the answer (the job waits as long as it takes)."""
    job.answer = asyncio.get_running_loop().create_future()
    session_events.publish(job.session_id, "dictation_question", {"job_id": job.id, "kind": kind, "text": question})
    try:
        return await job.answer
    finally:
        job.answer = None


async def _run(job: DictationJob) -> None:
    from .stt_client import STTError

    with session_scope(job.session_id):
        try:
            text = await _transcription(job)
            if text is not None:
                await _deliver(job, text)
        except (STTError, TimeoutError) as error:
            debug(f"❌ Whisper: {error}")
            _notice(job, "error", f"🎤 Whisper: {error}")
        except Exception as error:  # noqa: BLE001 — boundary of the job: the user sees the error, the log keeps the traceback
            log_exception("Dictation failed", error)
            _notice(job, "error", _t(job, "stt_failed", reason=str(error)))
        finally:
            job.path.unlink(missing_ok=True)
            _jobs.pop(job.id, None)
            session_events.publish(job.session_id, "dictation_finished", {"job_id": job.id})


def _t(job: DictationJob, key: str, **values: Any) -> str:
    from .i18n import t

    return t(key, lang=job.lang, **values)


async def _transcription(job: DictationJob) -> str | None:
    """The text of the recording; None when the user stopped it or nothing could be done (said so)."""
    from .audio_processing import get_audio_duration, transcription_device
    from .config import (
        WHISPER_CONFIRM_THRESHOLD_S,
        WHISPER_RTF_CPU,
        WHISPER_RTF_GPU,
        WHISPER_TRANSCRIBE_TIMEOUT_S,
    )
    from .formatting import format_number
    from .stt_client import get_default_client

    stt = get_default_client()
    if not await asyncio.to_thread(stt.is_ready):
        debug("🎤 Starting Whisper service...")
        await asyncio.to_thread(stt.ensure_ready)

    duration_s = await asyncio.to_thread(get_audio_duration, str(job.path))
    # Before the request the device is known only for "cpu"; for "auto" the service decides (cards,
    # free memory) and says so in its answer, so that estimate keeps the GPU factor.
    device = transcription_device(str(job.path))
    engine = device.upper()
    estimate_s = duration_s * (WHISPER_RTF_CPU if device == "cpu" else WHISPER_RTF_GPU)
    if duration_s:
        debug(
            f"🎤 Audio duration {format_number(duration_s / 60, 1)} min — estimated transcription "
            f"~{format_number(max(estimate_s, 6) / 60, 1)} min ({engine} engine)"
        )
    if estimate_s > WHISPER_TRANSCRIBE_TIMEOUT_S:
        debug(f"⚠️ Estimated ~{round(estimate_s / 60)} min exceeds the {WHISPER_TRANSCRIBE_TIMEOUT_S // 60} min transcribe timeout — aborted")
        _notice(job, "error", _t(job, "stt_estimate_too_long", minutes=round(estimate_s / 60), limit=WHISPER_TRANSCRIBE_TIMEOUT_S // 60))
        return None
    if estimate_s > WHISPER_CONFIRM_THRESHOLD_S:
        question = _t(job, "stt_confirm_long", filename=job.filename, minutes=round(estimate_s / 60), engine=engine)
        if not await _ask(job, "long", question):
            debug("🎤 Transcription cancelled by user")
            _notice(job, "info", _t(job, "stt_cancelled"))
            return None

    if job.source == "file":
        from .turn_service import post_bubble

        post_bubble(job.session_id, "aifred", _t(
            job, "stt_bubble_started", filename=job.filename, size=job.size_display, engine=engine,
        ), job.lang, in_history=False)
    debug(f"🎤 Transcribing audio: {job.filename} ({job.size_display}, {engine} engine)...")
    return await _transcribe(job)


async def _transcribe(job: DictationJob) -> str | None:
    """Transcribe (``transcribe_audio_auto``: the service picks the device). An audio file keeps its
    own language (forcing the interface's makes Whisper translate on the fly) and gets speaker labels
    (a recording of several people); a dictation is in the interface's language, one speaker."""
    from .audio_processing import transcribe_audio_auto
    from .formatting import format_number

    language = "auto" if job.source == "file" else job.lang
    transcription = await asyncio.to_thread(
        transcribe_audio_auto, str(job.path), language=language, diarize=job.source == "file",
    )
    text, seconds = transcription.text, transcription.time
    if transcription.device == "cpu":
        debug("⚠️ Transcribed on the CPU engine (slower)")
    if not text:
        debug("⚠️ Transcription returned empty text")
        _notice(job, "error", _t(job, "stt_empty"))
        return None
    debug(f"✅ Transcription complete ({format_number(seconds, 1)}s)")
    return str(text)


async def _deliver(job: DictationJob, text: str) -> None:
    from .config import TRANSCRIPT_TO_DOCUMENTS_THRESHOLD_CHARS
    from .logging_utils import CONSOLE_SEPARATOR
    from .turn_service import post_bubble

    if len(text) > TRANSCRIPT_TO_DOCUMENTS_THRESHOLD_CHARS:
        _save_long_transcript(job, text)
    elif job.source == "file":
        # In the history too: the agent can work with it.
        post_bubble(job.session_id, "aifred", _t(
            job, "stt_bubble_transcript", filename=job.filename, size=job.size_display, text=text,
        ), job.lang, in_history=True)
        debug("💬 Transcript added to chat bubble")
    elif not hand_on(job.session_id, text):
        session_events.publish(job.session_id, "dictation_text", {"job_id": job.id, "text": text})
    debug(CONSOLE_SEPARATOR)


def hand_on(session_id: str, text: str) -> bool:
    """A dictation's text goes straight to the AI as a turn (True), or into the input field for the
    user to check (False): with ``show_transcription`` on, or when it holds a mail address or a URL."""
    from .settings import persisted_settings
    from .turn_service import TurnRequest, submit_turn

    if persisted_settings().get("show_transcription") or needs_review(text):
        debug("✏️ Email/URL detected → edit mode" if needs_review(text) else "✏️ Text in input field → Ready for editing")
        return False
    submit_turn(TurnRequest(session_id, text))
    debug("🚀 Dictation sent to the AI")
    return True


def _save_long_transcript(job: DictationJob, text: str) -> None:
    """A long recording (a meeting) becomes a file in the documents, which the agent works on with
    its file tools, and a bubble with its link (in the history: "summarize it" works)."""
    from . import file_manager
    from .formatting import format_number
    from .turn_service import post_bubble

    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(job.filename)[0])[:60]
    name = f"transcript-{stem}-{datetime.now().strftime('%Y-%m-%d-%H%M')}.txt"
    result = file_manager.write_file(name, text)
    if not result.success:
        debug(f"❌ Writing to the documents folder failed: {result.detail}")
        _notice(job, "error", _t(job, "stt_transcript_save_failed", reason=result.detail))
        return
    chars = format_number(len(text) / 1000, 1)
    debug(f"📄 Transcript saved to the documents folder: {name} ({chars}k chars)")
    # A Markdown link, not raw HTML: the model imitates the pattern it sees here.
    link = f"[{name}](/_upload/documents/{name})"
    # A transcript with speaker labels gets the text that explains the anonymous [SPEAKER_xx] markers.
    key = "stt_bubble_saved_speakers" if "[SPEAKER_" in text else "stt_bubble_saved"
    post_bubble(job.session_id, "aifred", _t(job, key, transcript_link=link, filename=name, chars=chars), job.lang, in_history=True)
    _notice(job, "success", _t(job, "stt_transcript_saved", filename=name))
