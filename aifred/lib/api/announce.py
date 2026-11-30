"""Announce endpoints: a spoken announcement to FreeEcho.2 pucks, no LLM.

For callers that already have the text (e.g. Agent-Orc reading out an agent's
answer). The text goes through the same delivery path as the proactive alerts
(announce_to_channel → TTS of the FreeEcho.2 plugin → alert queue), so a
running announcement is not interrupted: items of one room play one after
the other. Token-guarded like inject/webhook, with ``Authorization: Bearer``.
"""

from typing import Annotated

from fastapi import Header
from pydantic import BaseModel, Field, model_validator

from ..auth import require_bearer_token
from ..config import (
    ANNOUNCE_PAUSE_MS,
)
from ..logging_utils import log_message
from ..message_processor import announce_into_rooms, resolve_announce_targets
from ..plugin_registry import require_channel_on
from ..tts_voices import ANNOUNCE_VOICE
from ..user_error import Missing, UpstreamFailed
from .app import api_app
from .schemas import CallerName

# Audio type of the puck chime: always the gentle one, "alarm" is not offered here
ANNOUNCE_AUDIO_TYPE = "notification"


class AnnounceRequest(BaseModel):
    """Spoken announcement request: ONE text or several paragraphs (``texts``)"""
    room: str = Field(
        ..., min_length=1,
        description="Room name from GET /audio/announce/rooms, '@group' for a group, '*' for all connected rooms",
    )
    text: str | None = Field(None, min_length=1, description="Text to read aloud")
    texts: list[Annotated[str, Field(min_length=1)]] | None = Field(
        None, min_length=1,
        description="Several paragraphs, read as ONE announcement (one start tone before the "
        "first, one end tone after the last, silence between them)",
    )
    pause_ms: int | None = Field(
        None, ge=0,
        description="Silence between the paragraphs of texts in ms (default ANNOUNCE_PAUSE_MS)",
    )
    speaker: CallerName
    route: str | None = Field(
        None, min_length=1,
        description="Name of the voice route (from voice_routes.json) this announcement belongs to: it is kept in "
        "that route's session of the room, not in the room's own. Unknown name: 404",
    )

    @model_validator(mode="after")
    def _exactly_one_of_text_and_texts(self) -> "AnnounceRequest":
        if (self.text is None) == (self.texts is None):
            raise ValueError("give exactly one of 'text' and 'texts'")
        return self

    @property
    def paragraphs(self) -> list[str]:
        return self.texts if self.texts is not None else [self.text or ""]


class AnnounceRoomsResponse(BaseModel):
    """Rooms that currently accept announcements"""
    rooms: list[str]


class AnnounceResponse(BaseModel):
    """Announcement response"""
    success: bool
    rooms: list[str]


@api_app.get("/audio/announce/rooms", response_model=AnnounceRoomsResponse, tags=["Audio"])
async def announce_rooms(authorization: str | None = Header(None)) -> dict[str, list[str]]:
    """The FreeEcho.2 rooms connected right now — the valid values of ``room``; 409 while the channel is off."""
    require_bearer_token("announce", authorization)
    require_channel_on("freeecho2")
    return {"rooms": resolve_announce_targets("freeecho2", "*")}


@api_app.post("/audio/announce", response_model=AnnounceResponse, tags=["Audio"])
async def announce(request: AnnounceRequest, authorization: str | None = Header(None)) -> dict[str, object]:
    """Read the text (or the paragraphs of ``texts`` as ONE announcement) aloud in ``room``
    (404 for an unknown or not connected room or an unknown ``route``, 409 while the channel is off)."""
    require_bearer_token("announce", authorization)
    require_channel_on("freeecho2")
    paragraphs = request.paragraphs
    rooms = resolve_announce_targets("freeecho2", request.room)
    if not rooms:
        raise Missing("no_echo_room", room=request.room)
    # Lazy: importing the plugin package pulls in the whole channel, the API module must not at load time
    from ...plugins.channels.freeecho2_channel.voice_routes import load_voice_routes

    if request.route is not None and request.route not in load_voice_routes():
        raise Missing("unknown_voice_route", route=request.route)

    pause_ms = ANNOUNCE_PAUSE_MS if request.pause_ms is None else request.pause_ms
    # One stream: whether a start tone before the first and an end tone after the last paragraph
    # are requested is a setting of the Echo plugin (which sound plays, the puck decides) —
    # no flags from the caller.
    metadata = {"audio_type": ANNOUNCE_AUDIO_TYPE, "proactive": True, "paragraph_pause_ms": pause_ms}
    # ONE text, the paragraphs divided by blank lines: the TTS service cuts it there and puts the pause between
    # them; the bubble shows them as paragraphs.
    spoken = "\n\n".join(paragraphs)
    # From outside: the announcement voice of the audio page speaks it, not AIfred's (unless that is its default).
    reached = await announce_into_rooms(
        "freeecho2", rooms, spoken, request.speaker, metadata, request.route, voice=ANNOUNCE_VOICE,
    )
    if not reached:
        raise UpstreamFailed("announcement_not_delivered")
    log_message(f"Announce API: {len(paragraphs)} paragraph(s), {sum(map(len, paragraphs))} characters to {reached}")
    return {"success": True, "rooms": reached}
