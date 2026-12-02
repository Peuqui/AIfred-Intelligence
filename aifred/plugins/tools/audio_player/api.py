"""The player's endpoints: a track streamed to the browser (HTTP range) and where it stands, the sources with their
index and the sandbox (its part of the audio page, frontend/AudioSources.vue), and the buttons of the page's player on
what plays in a session's tabs (browser_sink.py). The plugin reports the router as its ``api``; the core mounts it
behind the login cookie and the plugin's switch (409 while it is off)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from ....lib.logging_utils import log_message
from ....lib.plugin_base import plugin_text
from ....lib.user_error import BadRequest, Missing, UserError
from .config import PLUGIN_DIR
from .player_settings import build_configured_resolver

router = APIRouter()


class UnsupportedAudio(UserError):
    """A file of a format the player does not stream (415)."""

    status = 415


class RangeNotSatisfiable(UserError):
    """A range outside the file (416). No ValueError: the parser below turns those into 400."""

    status = 416


@router.get("/audio/file", tags=["Audio"])
async def audio_file(request: Request, key: str):
    """Stream an audio file by state_key. Supports HTTP Range for seeking.

    The key is resolved against the player's source map, so
    the LLM never sees raw paths. Path-traversal is rejected by the resolver.
    """
    from fastapi.responses import RedirectResponse, StreamingResponse

    from ....lib.audio_channels import ALLOWED_EXTENSIONS

    # Built outside the try: a corrupt settings.json raises JSONDecodeError, a ValueError
    # that must not be mistaken for the resolver's "unknown key".
    resolver = build_configured_resolver()
    try:
        src = resolver.resolve(key)
    except ValueError as exc:  # the resolver's reasons are written for the model (English)
        raise Missing("no_audio", catalog=PLUGIN_DIR, reason=str(exc)) from exc

    # HTTP streams: redirect the browser to the upstream URL — the browser
    # opens the connection itself, no proxying needed.
    if src.is_stream:
        return RedirectResponse(src.uri, status_code=302)

    file_path = Path(src.uri)
    if not file_path.is_file():
        raise Missing("audio_file_gone", catalog=PLUGIN_DIR)
    if file_path.suffix.lower() not in ALLOWED_EXTENSIONS:
        raise UnsupportedAudio("unsupported_audio_extension", catalog=PLUGIN_DIR, ext=file_path.suffix.lower())

    file_size = file_path.stat().st_size
    range_header = request.headers.get("range") or request.headers.get("Range")

    # Map extension → MIME type for HTML5 <audio>
    mime_map = {
        ".mp3": "audio/mpeg", ".wav": "audio/wav", ".ogg": "audio/ogg",
        ".flac": "audio/flac", ".m4a": "audio/mp4", ".opus": "audio/ogg",
        ".aac": "audio/aac", ".mp4": "audio/mp4", ".webm": "audio/webm",
    }
    media_type = mime_map.get(file_path.suffix.lower(), "application/octet-stream")

    chunk_size = 64 * 1024

    if range_header:
        # Parse "bytes=start-end" (RFC 7233, incl. suffix form "bytes=-N")
        try:
            unit, _, ranges = range_header.partition("=")
            if unit.strip().lower() != "bytes":
                raise ValueError("only bytes ranges supported")
            start_str, _, end_str = ranges.partition("-")
            if start_str:
                start = int(start_str)
                # Oversized end clamps to EOF per RFC — no 416 for that.
                end = min(int(end_str), file_size - 1) if end_str else file_size - 1
            elif end_str:
                # Suffix range "bytes=-N" = the LAST N bytes. Clients probe
                # file tails with this (m4a/mp4 moov lookup) — treating it
                # as start=0 served the wrong bytes with a valid-looking 206.
                suffix_len = int(end_str)
                if suffix_len <= 0:
                    raise ValueError("invalid suffix length")
                start = max(0, file_size - suffix_len)
                end = file_size - 1
            else:
                raise ValueError("empty range")
            if start >= file_size or start > end:
                raise RangeNotSatisfiable("range_not_satisfiable", catalog=PLUGIN_DIR)
        except (ValueError, AttributeError) as error:
            raise BadRequest("invalid_range", catalog=PLUGIN_DIR) from error

        length = end - start + 1

        async def iter_range():
            # File I/O via to_thread — a stalling medium (NFS, USB) must not
            # block the whole event loop.
            def _open_seeked():
                f = open(file_path, "rb")  # noqa: SIM115 — closed in the finally below, also in a thread
                f.seek(start)
                return f

            f = await asyncio.to_thread(_open_seeked)
            try:
                remaining = length
                while remaining > 0:
                    data = await asyncio.to_thread(f.read, min(chunk_size, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data
            finally:
                await asyncio.to_thread(f.close)

        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Cache-Control": "no-cache",
        }
        return StreamingResponse(iter_range(), status_code=206, media_type=media_type, headers=headers)

    # Full file response (with Accept-Ranges so the browser can seek later)
    async def iter_full():
        f = await asyncio.to_thread(open, file_path, "rb")
        try:
            while True:
                data = await asyncio.to_thread(f.read, chunk_size)
                if not data:
                    break
                yield data
        finally:
            await asyncio.to_thread(f.close)

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(file_size),
        "Cache-Control": "no-cache",
    }
    return StreamingResponse(iter_full(), media_type=media_type, headers=headers)


class AudioPositionRequest(BaseModel):
    """Browser → server: persist current playback position for resume."""
    state_key: str
    pos_sec: float
    duration_sec: float | None = None
    completed: bool = False


@router.post("/audio/position", tags=["Audio"])
async def audio_position(req: AudioPositionRequest):
    """Update audio_state.json from the browser's currentTime."""
    from .audio_state import audio_state
    if req.completed:
        audio_state.mark_completed(req.state_key)
        return {"status": "ok", "completed": True}
    # The URI is informational: a key whose source was removed meanwhile may
    # still report its position. Only that resolver verdict is tolerated; an
    # unreadable configuration propagates.
    resolver = build_configured_resolver()
    try:
        uri = resolver.resolve(req.state_key).uri
    except ValueError as exc:
        log_message(f"audio position for unresolvable key {req.state_key!r}: {exc}", "warning")
        uri = ""
    audio_state.update(
        key=req.state_key,
        uri=uri,
        pos_sec=float(req.pos_sec),
        duration_sec=float(req.duration_sec) if req.duration_sec else None,
    )
    return {"status": "ok"}


# ── The sources and the sandbox (lib: audio_library.py) ─────────────────────────────────────────────────────────
# Every source with its index count, a folder of the sandbox or a stream added, a source removed (only a label the
# source map knows), its index read anew (a run of the server, one at a time) or emptied; the sandbox.


class AudioSourceRow(BaseModel):
    label: str
    type: str = Field(description="local_folder or http_stream")
    target: str = Field(description="The folder it shows, or the stream's URL")
    is_symlink: bool
    indexed: int


class AudioLibrary(BaseModel):
    sources: list[AudioSourceRow]
    picker_root: str = Field(description="The sandbox new sources come from")
    indexing: str = Field(description="The source being read now ('' = none)")
    message: str = Field(description="The reading's state or its last outcome in words")


class AudioSourceAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(description="The folder, relative to the sandbox")


class AudioStreamAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(description="The stream's name (no '/', not a source's already)")
    url: str = Field(description="The stream's http:// or https:// address")


class AudioIndexStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    force: bool = Field(False, description="Every file anew, not only the changed ones")


class AudioSettingsChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    picker_root: str


class AudioDone(BaseModel):
    message: str


def _library() -> AudioLibrary:
    from dataclasses import asdict

    from .audio_library import indexing, picker_root, sources

    state = indexing()
    return AudioLibrary(sources=[AudioSourceRow(**asdict(source)) for source in sources()], picker_root=picker_root(),
                        indexing=state.running, message=state.message())


@router.get("/audio/sources", response_model=AudioLibrary, tags=["Audio"])
async def audio_sources() -> AudioLibrary:
    return await asyncio.to_thread(_library)


@router.post("/audio/sources", response_model=AudioDone, status_code=201, tags=["Audio"])
async def audio_source_add(adding: AudioSourceAdd) -> AudioDone:
    """A folder of the sandbox as a new source (a symlink under data/media/audio/); 422 for no folder or one that
    leads outside the sandbox."""
    from .audio_library import add_source

    label = await asyncio.to_thread(add_source, adding.path)
    log_message(f"🔊 Audio source {label!r} → {adding.path!r}")
    return AudioDone(message=plugin_text(PLUGIN_DIR, "audio_source_added", source=label))


@router.post("/audio/streams", response_model=AudioDone, status_code=201, tags=["Audio"])
async def audio_stream_add(adding: AudioStreamAdd) -> AudioDone:
    """An internet stream as a new source (kept in the player's settings.json); 422 for an empty name, one with a '/'
    or an address that is no http(s) URL, 409 for a name a source has already."""
    from .audio_library import add_stream

    label = await asyncio.to_thread(add_stream, adding.label, adding.url)
    log_message(f"🔊 Audio stream {label!r} → {adding.url.strip()!r}")
    return AudioDone(message=plugin_text(PLUGIN_DIR, "audio_stream_added", source=label))


@router.delete("/audio/sources/{label}", response_model=AudioDone, tags=["Audio"])
async def audio_source_remove(label: str) -> AudioDone:
    """Take a folder or a stream out, a folder with its index (the folder a symlink points to stays); 404 for a label
    the source map does not know."""
    from .audio_library import remove_source

    removed = await asyncio.to_thread(remove_source, label)
    log_message(f"🔊 Audio source {label!r} removed ({removed} index entries)")
    return AudioDone(message=plugin_text(PLUGIN_DIR, "audio_source_removed", source=label, count=removed))


@router.delete("/audio/sources/{label}/index", response_model=AudioDone, tags=["Audio"])
async def audio_source_clear(label: str) -> AudioDone:
    from .audio_library import clear_index

    removed = await asyncio.to_thread(clear_index, label)
    return AudioDone(message=plugin_text(PLUGIN_DIR, "audio_source_cleared", source=label, count=removed))


@router.post("/audio/sources/{label}/index", response_model=AudioLibrary, status_code=202, tags=["Audio"])
async def audio_source_index(label: str, start: AudioIndexStart) -> AudioLibrary:
    """Read a source's files anew into the index; answers at once, ``GET /audio/sources`` follows it. 409 while one
    runs, 404 for an unknown label."""
    from .audio_library import start_indexing

    start_indexing(label, start.force)
    return await asyncio.to_thread(_library)


@router.put("/audio/settings", response_model=AudioLibrary, tags=["Audio"])
async def audio_settings_change(change: AudioSettingsChange) -> AudioLibrary:
    """The sandbox (an absolute folder); 422 otherwise, nothing is written."""
    from .audio_library import change_settings

    await asyncio.to_thread(lambda: change_settings(root=change.picker_root))
    return await asyncio.to_thread(_library)


# ── The page's player on what plays in a session's tabs (browser_sink.py) ─────────────────────────────────────────


class MediaControl(BaseModel):
    action: Literal["pause", "resume", "stop", "seek", "ended"]
    position_sec: float = Field(0.0, description="seek: where to (relative: by how much)")
    relative: bool = False


@router.post("/sessions/{session_id}/media", tags=["Sessions"])
async def sessions_media(session_id: str, control: MediaControl, request: Request) -> dict[str, bool]:
    """The page player's buttons on what plays in the session's tabs, the same way an agent's tool goes
    (browser_sink.py): every tab follows. ``ended``: the page played the last track to its end. ``done`` is False when
    nothing played. The page has the path from the ``media`` event that started the track."""
    from ....lib.api.sessions import owned_session
    from . import browser_sink

    owned_session(request, session_id)
    target = f"browser:{session_id}"
    channel = browser_sink.BrowserChannel()
    match control.action:
        case "pause":
            done = await channel.pause(target)
        case "resume":
            done = await channel.resume(target)
        case "stop":
            done = await channel.stop(target)
        case "seek":
            done = await channel.seek(target, control.position_sec, relative=control.relative)
        case "ended":
            browser_sink.ended(session_id)
            done = True
    return {"done": done}
