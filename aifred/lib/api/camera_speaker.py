"""Speaking from the browser into a device a channel serves (e.g. a camera with a speaker): the core answers for an
address who can speak there and takes the audio to that channel's room (``camera_speakers.speaker_at``,
``message_processor.play_recording_in_room``). The core keeps no device and names no channel: what can speak at a
camera reports itself (``BaseChannel.speaker_room_for``), and the interface is neutral about it. Login cookie only.
"""

import asyncio
import os
import tempfile
from pathlib import Path

from fastapi import File, Query, Request, UploadFile
from pydantic import BaseModel, Field

from ..camera_speakers import speaker_at
from ..user_error import Missing, Unavailable
from .app import api_app


class SpeakerInfo(BaseModel):
    available: bool
    label: str = Field(description="The display name of the channel that can speak there (empty when none can)")


def _write_temp(data: bytes) -> Path:
    """The audio as its own file beside everything else (a temporary one, gone after the playing): a caller on the
    event loop runs this in a thread."""
    handle, name = tempfile.mkstemp(suffix=".webm")     # the name's ending: ffmpeg reads the container, not the name
    with os.fdopen(handle, "wb") as stream:
        stream.write(data)
    return Path(name)


@api_app.get("/camera-speaker", response_model=SpeakerInfo, tags=["Camera speaker"])
async def camera_speaker_info(address: str = Query(...)) -> SpeakerInfo:
    """Whether somebody can speak at the device ``address`` names (the address a page showing that device knows it
    by), and who that is."""
    from ..plugin_registry import get_channel, plugin_label

    speaker = speaker_at(address)
    if speaker is None:
        return SpeakerInfo(available=False, label="")
    plugin = get_channel(speaker.channel)
    assert plugin is not None      # speaker_at found it among the enabled channels
    return SpeakerInfo(available=True, label=plugin_label(plugin))


@api_app.post("/camera-speaker", status_code=204, tags=["Camera speaker"])
async def camera_speaker_talk(http: Request, address: str = Query(...), file: UploadFile = File(...)) -> None:
    """Speak into the device ``address`` names, from the logged-in user's browser: the audio goes to the channel that
    serves it and plays in its room, with the user's name as the label. An address
    nobody answers for is 404, a playing that fails is 503; the temporary file is gone afterwards either way."""
    from ..logging_utils import log_exception
    from ..message_processor import play_recording_in_room
    from .sessions import current_user

    speaker = speaker_at(address)
    if speaker is None:
        raise Missing("no_camera_speaker", address=address)
    who = current_user(http)
    path = await asyncio.to_thread(_write_temp, await file.read())
    try:
        await play_recording_in_room(speaker.channel, speaker.room, str(path), who)
    except RuntimeError as error:
        # The boundary: the reason goes to the log with its traceback, the caller reads a refusal in their language.
        log_exception(f"Camera speaker at {address!r}: playing failed", error)
        raise Unavailable("camera_speaker_failed", reason=str(error)) from error
    finally:
        await asyncio.to_thread(path.unlink, missing_ok=True)
