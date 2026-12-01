"""Dictation on the server (lib/dictation.py): the upload is checked, the job runs on its own and
hands the text on as the browser's dictation did (straight to the AI, into the input field, a bubble,
a file for a long transcript), questions go to the clients and wait for the answer. The STT service
and the turn are stand-ins; session file and event hub run for real."""

from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from starlette.testclient import TestClient

from aifred.lib.audio_processing import Transcription
from aifred.lib import (
    audio_processing,
    config,
    dictation,
    file_manager,
    session_events,
    session_storage,
    settings,
    stt_client,
    turn_service,
)

SESSION = "d" * 32


@pytest.fixture
def stt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """A session on disk, an STT service that says ``world["text"]``, a turn that only records."""
    monkeypatch.setattr(session_storage, "SESSION_DIR", tmp_path)
    session_storage._session_meta_cache.clear()
    session_storage.save_session(SESSION, {"data": {"chat_history": [], "llm_history": []}}, owner="ki")
    session_events._channels.pop(SESSION, None)
    world: dict[str, Any] = {
        "text": "Wie wird das Wetter morgen?", "duration": 5.0, "settings": {},
        "sent": [], "transcribed": [], "written": {},
    }

    class _Service:
        def is_ready(self) -> bool:
            return True

    def transcribe(path: str, language: str, diarize: bool) -> Transcription:
        world["transcribed"].append((language, diarize, Path(path).exists()))
        return Transcription(world["text"], 1.2, "cuda")

    def write_file(name: str, text: str) -> Any:
        world["written"][name] = text
        return SimpleNamespace(success=True, detail="")

    monkeypatch.setattr(stt_client, "get_default_client", lambda: _Service())
    monkeypatch.setattr(audio_processing, "get_audio_duration", lambda path: world["duration"])
    monkeypatch.setattr(audio_processing, "transcribe_audio_auto", transcribe)
    monkeypatch.setattr(file_manager, "write_file", write_file)
    monkeypatch.setattr(settings, "persisted_settings", lambda: world["settings"])
    def submit(request: turn_service.TurnRequest) -> bool:
        world["sent"].append(request)
        return False

    monkeypatch.setattr(turn_service, "submit_turn", submit)
    yield world
    session_storage._session_meta_cache.clear()
    session_events._channels.pop(SESSION, None)


def _events(kind: str) -> list[dict[str, Any]]:
    return [event.data for event in session_events.replay_after(SESSION, 0) if event.kind == kind]


def _chat() -> list[dict[str, Any]]:
    session = session_storage.load_session(SESSION)
    assert session is not None
    history: list[dict[str, Any]] = session["data"]["chat_history"]
    return history


def _dictate(source: str = "mic", answers: tuple[bool, ...] = (), name: str = "aufnahme.webm") -> dictation.DictationJob:
    async def scenario() -> dictation.DictationJob:
        job = await dictation.accept(uuid.uuid4().hex, SESSION, name, io.BytesIO(b"audio"), source, "de")
        assert job.task is not None
        for reply in answers:
            for _ in range(10_000):      # bounded: a missing question fails the test instead of hanging it
                if job.answer is not None:
                    break
                await asyncio.sleep(0)
            assert dictation.answer(SESSION, job.id, reply)
        await job.task
        return job

    return asyncio.run(scenario())


def test_a_dictation_goes_straight_to_the_ai(stt: dict[str, Any]) -> None:
    job = _dictate()
    assert [(request.session_id, request.text) for request in stt["sent"]] == [(SESSION, "Wie wird das Wetter morgen?")]
    assert stt["transcribed"] == [("de", False, True)]        # the interface's language, one speaker
    assert not job.path.exists()                                # the upload is gone
    assert _events("dictation_finished") == [{"job_id": job.id}]


def test_with_show_transcription_the_text_goes_into_the_input_field(stt: dict[str, Any]) -> None:
    stt["settings"] = {"show_transcription": True}
    _dictate()
    assert stt["sent"] == [] and _events("dictation_text")[0]["text"] == "Wie wird das Wetter morgen?"


def test_a_mail_address_is_shown_for_checking_instead_of_sent(stt: dict[str, Any]) -> None:
    stt["text"] = "Schreib an peter at beispiel punkt de"
    _dictate()
    assert stt["sent"] == [] and _events("dictation_text")


def test_an_audio_file_gets_its_transcript_as_a_bubble_the_agent_knows(stt: dict[str, Any]) -> None:
    _dictate("file", name="interview.mp3")
    assert stt["transcribed"] == [("auto", True, True)]       # own language, speaker labels
    started, transcript = _chat()
    assert "interview.mp3" in started["content"] and "Wie wird das Wetter morgen?" in transcript["content"]
    session = session_storage.load_session(SESSION)
    assert session is not None
    assert [entry["content"] for entry in session["data"]["llm_history"]] == [f"[AIFRED]: {transcript['content']}"]


def test_a_long_transcript_becomes_a_document_with_a_link(stt: dict[str, Any]) -> None:
    stt["text"] = "Wort " * (config.TRANSCRIPT_TO_DOCUMENTS_THRESHOLD_CHARS // 4)
    _dictate()
    [name] = stt["written"]
    assert name.startswith("transcript-aufnahme-") and stt["sent"] == []
    assert f"/_upload/documents/{name}" in _chat()[-1]["content"]
    assert _events("notice")[-1]["level"] == "success"


def test_a_long_transcription_waits_for_the_users_yes(stt: dict[str, Any]) -> None:
    stt["duration"] = (config.WHISPER_CONFIRM_THRESHOLD_S + 60) / config.WHISPER_RTF_GPU
    _dictate(answers=(False,))
    assert stt["transcribed"] == [] and _events("dictation_question")[0]["kind"] == "long"
    _dictate(answers=(True,))
    assert len(stt["transcribed"]) == 1 and stt["sent"]


def test_a_transcription_above_the_time_limit_does_not_start(stt: dict[str, Any]) -> None:
    stt["duration"] = (config.WHISPER_TRANSCRIBE_TIMEOUT_S + 60) / config.WHISPER_RTF_GPU
    _dictate()
    assert stt["transcribed"] == [] and _events("notice")[0]["level"] == "error"


def test_an_upload_above_the_limit_is_refused_without_reading_it(stt: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    class CountingUpload(io.BytesIO):
        bytes_read = 0

        def read(self, size: int | None = -1) -> bytes:
            data = super().read(size)
            self.bytes_read += len(data)
            return data

    monkeypatch.setattr(config, "AUDIO_UPLOAD_MAX_MB", 1)
    upload = CountingUpload(b"\0" * (2 * 1024 * 1024))

    async def scenario() -> None:
        with pytest.raises(dictation.DictationRejected):
            await dictation.accept(uuid.uuid4().hex, SESSION, "lang.wav", upload, "file", "de")

    asyncio.run(scenario())
    assert upload.bytes_read == 0 and dictation._jobs == {}


def test_the_estimate_follows_the_device_of_the_request(stt: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    # Just over the confirm threshold with the CPU factor, far below it with the GPU factor.
    stt["duration"] = (config.WHISPER_CONFIRM_THRESHOLD_S + 60) / config.WHISPER_RTF_CPU
    _dictate()
    assert _events("dictation_question") == []                      # device "auto": GPU factor
    monkeypatch.setattr(config, "WHISPER_GPU_MIN_FILE_MB", 0)         # every file goes to the CPU
    _dictate(answers=(True,))
    [question] = _events("dictation_question")
    assert "CPU" in question["text"]


def test_an_unknown_format_is_refused_before_anything_is_stored(stt: dict[str, Any]) -> None:
    async def scenario() -> None:
        with pytest.raises(dictation.DictationRejected):
            await dictation.accept(uuid.uuid4().hex, SESSION, "notiz.txt", io.BytesIO(b"x"), "mic", "de")
        with pytest.raises(dictation.DictationRejected):
            await dictation.accept("kein-uuid", SESSION, "aufnahme.webm", io.BytesIO(b"x"), "mic", "de")

    asyncio.run(scenario())


def test_an_answer_needs_an_open_question_of_the_own_session(stt: dict[str, Any]) -> None:
    assert not dictation.answer(SESSION, "gibt-es-nicht", True)


# ── The endpoints ────────────────────────────────────────────────────────


@pytest.fixture
def client(stt: dict[str, Any]) -> TestClient:
    from aifred.lib.api.app import api_app
    from aifred.lib.auth import sign_username
    from aifred.lib.auth import USERNAME_COOKIE_NAME

    session_storage.create_empty_session("e" * 32, owner="lord")
    test_client = TestClient(api_app)
    test_client.cookies.set(USERNAME_COOKIE_NAME, sign_username("ki"))
    return test_client


def test_the_endpoints_take_uploads_for_the_own_sessions_only(client: TestClient, stt: dict[str, Any]) -> None:
    audio = {"file": ("aufnahme.webm", b"audio", "audio/webm")}
    job_id = uuid.uuid4().hex
    response = client.post(f"/sessions/{SESSION}/dictation", files=audio, data={"source": "mic", "job_id": job_id})
    assert response.status_code == 202 and response.json()["job_id"] == job_id
    other = {"job_id": uuid.uuid4().hex}
    assert client.post(f"/sessions/{'e' * 32}/dictation", files=audio, data=other).status_code == 404
    assert client.post(f"/sessions/{SESSION}/dictation", files={"file": ("x.txt", b"x", "text/plain")}, data=other).status_code == 422
    assert client.post(f"/sessions/{SESSION}/dictation/nix/answer", json={"yes": True}).status_code == 404


def test_the_endpoint_refuses_an_upload_above_the_limit(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "AUDIO_UPLOAD_MAX_MB", 1)
    big = {"file": ("lang.wav", b"\0" * (2 * 1024 * 1024), "audio/wav")}
    response = client.post(f"/sessions/{SESSION}/dictation", files=big, data={"job_id": uuid.uuid4().hex})
    assert response.status_code == 422 and dictation._jobs == {}


# ── The browser's own recognition ────────────────────────────────────────


def test_the_browsers_text_follows_the_same_rule_as_a_transcription(client: TestClient, stt: dict[str, Any]) -> None:
    def post(text: str) -> Any:
        return client.post(f"/sessions/{SESSION}/dictation/text", json={"text": text})

    assert post("Wie spät ist es?").json() == {"sent": True}
    assert [request.text for request in stt["sent"]] == ["Wie spät ist es?"]
    assert post("Schreib an peter at beispiel punkt de").json() == {"sent": False}    # for checking first
    stt["settings"] = {"show_transcription": True}
    assert post("Wie spät ist es?").json() == {"sent": False}
    assert len(stt["sent"]) == 1
    assert post("   ").status_code == 422
    assert client.post(f"/sessions/{'e' * 32}/dictation/text", json={"text": "x"}).status_code == 404


def test_an_unreadable_settings_file_is_never_replaced_by_a_few_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings_file = tmp_path / "settings.json"
    settings_file.write_text("{ kaputt", encoding="utf-8")
    monkeypatch.setattr(settings, "SETTINGS_FILE", settings_file)
    with pytest.raises(settings.SettingsFileError):
        settings.update_settings({"dictation_engine": "browser"})
    assert settings_file.read_text(encoding="utf-8") == "{ kaputt"
