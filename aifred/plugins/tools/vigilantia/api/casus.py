"""Vigilantia's events (the Casus): a page of the list with its filters (every event, or one row per occurrence), the
choices of the filters, the film of one occurrence (its burst films, else its pictures in order), a stream that says when an event was
stored, a person assigned to a face event, events deleted one by one or as filtered. Thin over ``lib/casus.py``.

Under ``/vigilantia/casus/…``: ``/vigilantia/events/{source}`` is the live stream of a camera's image analysis."""

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import StreamingResponse

from .....lib.api.schemas import ChoiceOption
from .....lib.casus import EventFilter
from .....lib.config import VISION_CASUS_PAGE_SIZE
from .....lib.logging_utils import log_message
from .....lib.server_shutdown import until_shutdown
from .routers import privacy_router, router


class CasusEvent(BaseModel):
    id: int
    source_id: str
    source_name: str
    event_type: str
    timestamp: str = Field(description="ISO, local time")
    date_display: str
    time_display: str
    crop_url: str = Field(description="The face crop (face events), '' without")
    has_frame: bool = Field(description="The wide picture is kept (not after a burst: it lives in the film): /vigilantia/frame?id=")
    has_zoom: bool = Field(description="A tele picture of the same moment: /vigilantia/frame?id=&zoom=1")
    has_thumb: bool = Field(description="A small preview of the wide picture is kept (after a burst): /vigilantia/frame?id=&thumb=1")
    has_zoom_thumb: bool = Field(description="A small preview of the tele picture is kept: /vigilantia/frame?id=&zoom=1&thumb=1")
    has_film: bool = Field(description="The occurrence has burst films or a series of pictures to play (its film)")
    face_id: int | None
    face_name: str = Field(description="The person assigned")
    matched_name: str = Field(description="The person the recognition guesses, while none is assigned")
    description: str = Field(description="What the image model said about the event")
    cluster_id: str = Field(description="Its occurrence ('' = on its own)")
    cluster_member_count: int = Field(description="Grouped: how many events the occurrence has (0 on its own)")


def _casus_events(events: list[dict[str, Any]]) -> list[CasusEvent]:
    """The rows as the page gets them (touches the disk and the database per row: call it in a thread)."""
    from .....lib.casus import has_film

    return [
        CasusEvent(**event, has_frame=bool(event["frame_path"]),
                   has_film=has_film(str(event["source_id"]), str(event["cluster_id"])))
        for event in events
    ]


class CasusPage(BaseModel):
    events: list[CasusEvent]
    total: int = Field(description="How many events (grouped: occurrences) the filter lists in all")
    offset: int
    page_size: int


class CasusChoices(BaseModel):
    sources: list[ChoiceOption] = Field(description="Every source events were stored for")
    types: list[ChoiceOption]
    faces: list[ChoiceOption] = Field(description="Every person, by id")
    taggable_types: list[str] = Field(description="The event types a person can be assigned to")


class CasusFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = ""
    type: str = "all"
    face: str = Field("all", description="'all', 'unknown' (not confirmed by a person) or the id of a person")


class FaceAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    face_id: int | None = Field(description="null takes the assignment back")


class Deleted(BaseModel):
    deleted: int


@privacy_router.get("/vigilantia/casus/events", response_model=CasusPage, tags=["Vigilantia"])
async def casus_events(
    source: str = "", type: str = "all", face: str = "all", grouped: bool = False,
    offset: int = Query(0, ge=0), limit: int = Query(VISION_CASUS_PAGE_SIZE, ge=1, le=VISION_CASUS_PAGE_SIZE),
) -> CasusPage:
    """The events from ``offset`` on, newest first; ``grouped``: one row per occurrence (its newest event). With
    ``limit=1`` the picture at one position of the list (the slideshow over every page). 422 for an unknown filter."""
    from .....lib.casus import page

    events, total = await asyncio.to_thread(
        page, EventFilter(source=source, type=type, face=face), grouped=grouped, offset=offset, limit=limit,
    )
    return CasusPage(
        events=await asyncio.to_thread(_casus_events, events),
        total=total, offset=offset, page_size=VISION_CASUS_PAGE_SIZE,
    )


class CasusRecent(BaseModel):
    armed: bool = Field(description="The eye watches in the background")
    has_watched_camera: bool = Field(description="A camera is set to be watched in the background (auto_start)")
    window_minutes: int
    recent: int = Field(description="Events stored in the last window_minutes")
    events: list[CasusEvent] = Field(description="The newest events")
    refresh_seconds: int = Field(description="How often the badge asks again (older events leave the window)")


@router.get("/vigilantia/casus/recent", response_model=CasusRecent, tags=["Vigilantia"])
async def casus_recent() -> CasusRecent:
    """Vigilantia's row in the chat: the eye, whether a camera is watched, how many events the last minutes brought,
    the newest ones."""
    from .....lib.casus import recent
    from .....lib.config import (
        VISION_BADGE_EVENTS,
        VISION_BADGE_REFRESH_SEC,
        VISION_BADGE_WINDOW_MIN,
    )
    from .....lib.vigilantia import vigilantia
    from .....lib.vision_store import VisionStore

    events, count = await asyncio.to_thread(recent, VISION_BADGE_WINDOW_MIN, VISION_BADGE_EVENTS)
    sources = await asyncio.to_thread(VisionStore().list_sources)
    return CasusRecent(
        armed=(await asyncio.to_thread(vigilantia)).armed,
        has_watched_camera=any(source.get("auto_start") for source in sources),
        window_minutes=VISION_BADGE_WINDOW_MIN, recent=count,
        events=await asyncio.to_thread(_casus_events, events),
        refresh_seconds=VISION_BADGE_REFRESH_SEC,
    )


@privacy_router.get("/vigilantia/casus/choices", response_model=CasusChoices, tags=["Vigilantia"])
async def casus_choices() -> CasusChoices:
    from .....lib.casus import TAGGABLE_TYPES, choices
    from .....lib.prompt_loader import get_language

    offered = await asyncio.to_thread(choices, get_language())
    return CasusChoices(
        sources=[ChoiceOption(id=source, label=label) for source, label in offered.sources],
        types=[ChoiceOption(id=key, label=label) for key, label in offered.types],
        faces=[ChoiceOption(id=str(face_id), label=name) for face_id, name in offered.faces],
        taggable_types=list(TAGGABLE_TYPES),
    )


class FilmPicture(BaseModel):
    id: int
    has_zoom: bool


class FilmClipInfo(BaseModel):
    label: str = Field(description="The lens, in the language of the interface")
    url: str = Field(description="The burst film (.mp4) as the browser loads it")


class CasusFilm(BaseModel):
    clips: list[FilmClipInfo] = Field(description="The burst films of the occurrence, oldest first")
    pictures: list[FilmPicture] = Field(description="Without films: the occurrence's pictures, oldest first")


@privacy_router.get("/vigilantia/casus/events/{event_id}/film", response_model=CasusFilm, tags=["Vigilantia"])
async def casus_film(event_id: int) -> CasusFilm:
    """What the event's film button plays: the burst films of its occurrence, or without them its pictures, oldest
    first (the event alone without a cluster); 404 for no event."""
    from .....lib.casus import film

    played = await asyncio.to_thread(film, event_id)
    return CasusFilm(
        clips=[FilmClipInfo(label=clip.label, url=clip.url) for clip in played.clips],
        pictures=[FilmPicture(id=picture_id, has_zoom=has_zoom) for picture_id, has_zoom in played.pictures],
    )


@router.get("/vigilantia/casus/stream", tags=["Vigilantia"])
async def casus_stream() -> StreamingResponse:
    """Server-sent events: ``stored`` with ``{latest}`` (the newest event id) once at the start and whenever an
    event was stored; the page loads its list again then."""
    from .....lib.vision_store import VisionStore, stored_events

    async def stream() -> AsyncGenerator[bytes, None]:
        yield f"event: stored\ndata: {json.dumps({'latest': await asyncio.to_thread(VisionStore().latest_event_id)})}\n\n".encode()
        async for _ in stored_events():
            latest = await asyncio.to_thread(VisionStore().latest_event_id)
            yield f"event: stored\ndata: {json.dumps({'latest': latest})}\n\n".encode()

    return StreamingResponse(until_shutdown(stream()), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.put("/vigilantia/casus/events/{event_id}/face", status_code=204, tags=["Vigilantia"])
async def casus_assign_face(event_id: int, assignment: FaceAssignment) -> None:
    """Assign a person to a face event, or take the assignment back; 404 for no event, 422 for no such person or an
    event without a face."""
    from .....lib.casus import assign_face

    await asyncio.to_thread(assign_face, event_id, assignment.face_id)
    log_message(f"🗂️ Casus: event {event_id} → person {assignment.face_id}")


# Deleting stays possible with the Vigilantia plugin off (data protection): the plugin's privacy endpoints.
@privacy_router.delete("/vigilantia/casus/events/{event_id}", status_code=204, tags=["Vigilantia"])
async def casus_delete_event(event_id: int) -> None:
    """Delete the event with its pictures; 404 for no event."""
    from .....lib.casus import delete_event

    await asyncio.to_thread(delete_event, event_id)
    log_message(f"🗂️ Casus: event {event_id} deleted")


@privacy_router.post("/vigilantia/casus/events/delete", response_model=Deleted, tags=["Vigilantia"])
async def casus_delete_matching(chosen: CasusFilter) -> Deleted:
    """Delete every event the filter lists (every event without a filter) with its pictures; 422 for an unknown
    filter."""
    from .....lib.casus import delete_matching

    deleted = await asyncio.to_thread(delete_matching, EventFilter(**chosen.model_dump()))
    log_message(f"🗂️ Casus: {deleted} events deleted ({chosen.model_dump()})")
    return Deleted(deleted=deleted)


# ── The image model on events: one event analysed, every event without a description described ──


class AnalysisState(BaseModel):
    running: int = Field(description="The event being analysed (0 = none)")
    last: int = Field(description="The event analysed last")
    error: str = Field(description="Why that one failed ('' = it did not)")


class DescribeAllState(BaseModel):
    running: bool
    cancelling: bool
    events: int
    clusters: int
    processed: int
    failed: int
    outcome: str = Field(description="After a run: done, cancelled, nothing, busy, no_describer, error ('' before the first)")
    message: str = Field(description="The state in words")


class CasusRuns(BaseModel):
    analysis: AnalysisState
    describe_all: DescribeAllState


def _runs() -> CasusRuns:
    from .....lib.casus import analysis, describe_all
    from .....lib.prompt_loader import get_language

    state = describe_all()
    return CasusRuns(
        analysis=AnalysisState(**vars(analysis())),
        describe_all=DescribeAllState(
            running=state.running, cancelling=state.cancelling, events=state.events, clusters=state.clusters,
            processed=state.processed, failed=state.failed, outcome=state.outcome, message=state.message(get_language()),
        ),
    )


@router.get("/vigilantia/casus/runs", response_model=CasusRuns, tags=["Vigilantia"])
async def casus_runs() -> CasusRuns:
    """The analysis of one event and the description of every event: what runs, how far, how the last one ended."""
    return _runs()


@router.post("/vigilantia/casus/events/{event_id}/analyze", response_model=CasusRuns, status_code=202, tags=["Vigilantia"])
async def casus_analyze(event_id: int) -> CasusRuns:
    """Let the image model describe one event (it loads the model if it must); answers at once, ``runs`` follows it.
    409 while another event is analysed, 404 for no event, 422 for an event without a picture."""
    from .....lib.casus import start_analysis

    start_analysis(event_id)
    log_message(f"🗂️ Casus: event {event_id} goes to the image model")
    return _runs()


@router.post("/vigilantia/casus/describe-all", response_model=CasusRuns, status_code=202, tags=["Vigilantia"])
async def casus_describe_all() -> CasusRuns:
    """Describe every event without a description, once per occurrence, by the describer list (it stops when none can
    describe); answers at once, ``runs`` follows it. 409 while it runs."""
    from .....lib.casus import start_describe_all

    start_describe_all()
    log_message("🗂️ Casus: every event without a description goes to the image model")
    return _runs()


@router.delete("/vigilantia/casus/describe-all", response_model=CasusRuns, tags=["Vigilantia"])
async def casus_describe_all_cancel() -> CasusRuns:
    """Stop the run after the occurrence it describes now (its request to the model is cut off)."""
    from .....lib.casus import cancel_describe_all

    cancel_describe_all()
    return _runs()
