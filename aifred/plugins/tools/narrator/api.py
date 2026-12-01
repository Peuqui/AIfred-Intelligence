"""The narrator's endpoints: the voice it reads files with per engine (its row on the audio page, frontend/VoiceRow.vue).
The plugin reports the router as its ``api``; the core mounts it behind the login cookie and the plugin's switch.
The voices live in settings.json under ``narrator_voices``; what an engine offers is the TTS service's catalog."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ....lib.logging_utils import log_message
from ....lib.settings import persisted_settings, update_settings
from ....lib.user_error import Invalid, NotDone, Unavailable

router = APIRouter()


class NarratorVoice(BaseModel):
    engine: str
    voice: str
    voices: list[str]


class NarratorChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: str


def narrator_voice(engine: str, choices: list[str]) -> str:
    """The narrator's voice on ``engine``: the saved one when the engine still offers it, else its first."""
    saved = str(persisted_settings().get("narrator_voices", {}).get(engine, ""))
    if saved and saved in choices:
        return saved
    return choices[0] if choices else ""


def set_narrator_voice(engine: str, voice: str) -> bool:
    voices = {**persisted_settings().get("narrator_voices", {}), engine: voice}
    return update_settings({"narrator_voices": voices})


def _narrator(engine: str) -> NarratorVoice:
    from ....lib.tts_client import TTSSuiteUnreachable
    from ....lib.tts_service import voice_names

    try:
        voices = voice_names(engine)
    except TTSSuiteUnreachable as error:
        raise Unavailable("tts_service_unreachable", reason=str(error)) from error
    return NarratorVoice(engine=engine, voice=narrator_voice(engine, voices), voices=voices)


@router.get("/speech/narrator/{engine}", response_model=NarratorVoice, tags=["Speech"])
async def speech_narrator(engine: str) -> NarratorVoice:
    """The voice the narrator reads files with on ``engine``."""
    return await asyncio.to_thread(_narrator, engine)


@router.put("/speech/narrator/{engine}", response_model=NarratorVoice, tags=["Speech"])
async def speech_narrator_change(engine: str, change: NarratorChange) -> NarratorVoice:
    offered = await asyncio.to_thread(_narrator, engine)
    if change.voice not in offered.voices:
        raise Invalid("no_voice", engine=engine, voice=change.voice)
    if not set_narrator_voice(engine, change.voice):
        raise NotDone("settings_not_saved")
    log_message(f"🔊 Narrator voice on {engine}: {change.voice}")
    return await asyncio.to_thread(_narrator, engine)
