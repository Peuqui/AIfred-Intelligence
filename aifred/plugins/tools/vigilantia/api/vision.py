"""Vision endpoints: snapshot/stream/events, face enrollment/Personarium,
event frames, zone masks and motion tuning."""

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .....lib.api.schemas import ChoiceOption, SystemActionResponse
from .....lib.logging_utils import log_message
from .....lib.server_shutdown import until_shutdown
from .....lib.user_error import BadRequest, Invalid, Missing, UpstreamFailed

# resolve_source_resolution lives in camera_utils.py — shared with the
# plugin tools so popup-UI resolution and tool-call resolution match.
from ..camera_utils import resolve_source_resolution as _resolve_resolution
from ..camera_utils import scale_jpeg
from ..config import PLUGIN_DIR
from ..vision_settings import load_vision_settings, update_vision_settings
from .casus import Deleted
from .routers import privacy_router, router


@router.get("/vigilantia/snapshot/{source_id:path}", tags=["Vigilantia"])
async def vision_snapshot_endpoint(
    source_id: str, width: int = 0, height: int = 0
) -> Response:
    """Liefert einen frischen JPEG-Snapshot der genannten Frame-Source.

    Geht durch den FrameHub: wenn schon ein Stream / Watcher läuft,
    bekommt der Snapshot den nächsten Frame aus dem laufenden Loop —
    kein zweiter V4L2-Open. Wenn niemand sonst zugreift, startet der
    Hub einen kurzen Reader und beendet ihn nach Grace-Period.
    """
    from ..frame_hub import get_default_hub
    from ..frame_sources import get as get_source

    src = get_source(source_id)
    if src is None:
        raise Missing("unknown_camera", catalog=PLUGIN_DIR, camera=source_id)
    w, h = _resolve_resolution(source_id, width, height)
    hub = get_default_hub()
    try:
        frame = await hub.snapshot(src, width=w, height=h)
    except (TimeoutError, RuntimeError) as e:  # no frame in time, or the stream ended without one
        raise UpstreamFailed("photo_failed", catalog=PLUGIN_DIR, camera=source_id) from e
    return Response(
        content=frame.image_bytes,
        media_type=f"image/{frame.format}",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
        },
    )


# Boundary string used in the multipart MJPEG response. Must match the
# `boundary=` parameter in the Content-Type header exactly.
_MJPEG_BOUNDARY = b"--frame"


def _encode_mjpeg_chunk(frame: Any) -> bytes:
    return bytes(
        _MJPEG_BOUNDARY
        + b"\r\nContent-Type: image/"
        + frame.format.encode()
        + b"\r\nContent-Length: "
        + str(len(frame.image_bytes)).encode()
        + b"\r\n\r\n"
        + frame.image_bytes
        + b"\r\n"
    )


class _MotionOverlay:
    """Brennt die rohe MOG2-Foreground-Maske halbtransparent blau in jeden
    Frame — fürs Bewegungs-Tuning im Zonen-Editor.

    Eigener Detector-State pro Stream (kein globaler Zustand über Requests),
    mit denselben MOG2-Params wie der Watcher, damit die sichtbaren Pixel
    repräsentativ sind. BEWUSST ohne zone_mask: der Nutzer soll auch das
    Rauschen sehen, das er gerade wegmaskieren will. Die Prozent-Auswertung
    (gegen die gemalte Maske) macht der Browser anhand der blauen Pixel —
    der Server bleibt zustandslos.
    """

    # Gesättigtes Blau (BGR), das nach dem Blend immer B >> R und B >> G hat;
    # der Browser erkennt die Foreground-Pixel daran zuverlässig wieder.
    _BLUE = (255.0, 40.0, 0.0)
    _ALPHA = 0.6  # Anteil Blau im Blend (Rest: Originalbild)

    def __init__(self) -> None:
        import numpy as np

        from ..vision_filters import MotionDetector
        from ..vision_watch_types import WatchConfig

        cfg = WatchConfig()
        self._det = MotionDetector(
            history=cfg.motion_history_frames,
            var_threshold=cfg.motion_var_threshold,
            warmup_frames=cfg.motion_warmup_frames,
            return_mask=True,
        )
        self._np = np

    def apply(self, frame: Any) -> Any:
        import dataclasses

        import cv2

        np = self._np
        mask = self._det.process(frame).foreground_mask
        if mask is None or not mask.any():
            return frame
        img = cv2.imdecode(np.frombuffer(frame.image_bytes, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return frame
        if mask.shape[:2] != img.shape[:2]:
            mask = cv2.resize(
                mask, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_NEAREST
            )
        sel = mask > 0
        blue = np.array(self._BLUE, dtype=np.float32)
        img[sel] = (
            (1.0 - self._ALPHA) * img[sel].astype(np.float32) + self._ALPHA * blue
        ).astype(np.uint8)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if not ok:
            return frame
        return dataclasses.replace(frame, image_bytes=buf.tobytes(), format="jpeg")


async def _mjpeg_stream(
    source: Any, fps: float, width: int = 0, height: int = 0,
    motion_overlay: bool = False,
) -> Any:
    """Async generator yielding MJPEG frames (multipart/x-mixed-replace).

    Geht durch den FrameHub — egal wie viele Browser-Tabs, Watcher
    oder Snapshots gerade aktiv sind, der Hub hält genau einen
    V4L2-Reader pro Source offen. Vorher gab es zwei Pfade (direkter
    source.stream vs. bus.subscribe), die je nach Watcher-Zustand
    umgeschaltet wurden und beim Toggle blackouts produzierten — der
    Hub löst das strukturell.

    ``fps`` ist die vom Browser gewünschte Anzeige-Rate. Der Hub
    selbst läuft mit ``max(fps aller Subscriber)``; dieser Stream
    drosselt clientseitig auf das vom User angeforderte Tempo —
    sonst wirkt das Bildrate-Dropdown nicht, weil der Watcher den
    Hub auf 10 fps zwingt und alle Frames an den Browser durch-
    gereicht werden.
    """
    import time

    from ..frame_hub import get_default_hub

    hub = get_default_hub()
    # Drossel-Intervall in Sekunden. Bei fps <= 0 (Manual-Modus) wird
    # dieser Pfad eh nicht genutzt — der Browser holt einzeln über
    # /vigilantia/snapshot.
    interval = 1.0 / max(0.01, float(fps))
    last_emit = 0.0
    overlay = _MotionOverlay() if motion_overlay else None
    async for frame in hub.subscribe(
        source, name="mjpeg-live-preview", fps=fps, width=width, height=height,
    ):
        now = time.monotonic()
        if now - last_emit < interval:
            continue
        last_emit = now
        if overlay is not None:
            frame = overlay.apply(frame)
        yield _encode_mjpeg_chunk(frame)


@router.get("/vigilantia/stream/{source_id:path}", tags=["Vigilantia"])
async def vision_stream_endpoint(
    source_id: str, fps: float = 1.0, width: int = 0, height: int = 0,
    overlay: str = "",
) -> Any:
    """MJPEG-Live-Stream der genannten Frame-Source.

    Browser-side: einfach ``<img src="/api/vigilantia/stream/cam/v4l2_0?fps=2">``.
    Der Server hält die Connection offen und liefert kontinuierlich
    JPEGs als multipart/x-mixed-replace. Bei ``fps=0`` setzen wir
    intern auf 1.0 als Minimum — wer wirklich manuelle Frames will,
    nutzt /vigilantia/snapshot.

    Akzeptiert ``fps`` zwischen 0.1 und 30. Werte außerhalb werden
    geklammert. ``width``/``height`` überschreiben den persistierten
    Per-Source-Default; ``0/0`` fällt auf vision_store zurück (gleiche
    Resolve-Logik wie beim Snapshot-Endpoint).

    ``overlay=motion`` brennt die rohe Bewegungsmaske halbtransparent blau
    ein (Zonen-Editor-Tuning) — eigener MOG2-State pro Stream, zustandslos.
    """
    from starlette.responses import StreamingResponse

    from ..frame_sources import get as get_source

    src = get_source(source_id)
    if src is None:
        raise Missing("unknown_camera", catalog=PLUGIN_DIR, camera=source_id)
    # NOTE: deliberately NOT calling src.is_available() here. That
    # method opens cv2.VideoCapture to probe, which races against the
    # previous stream's release() during a stream-switch — the probe
    # fails with "can't open camera by index", we'd return 503, the
    # browser sees an error and shows black. The actual open in
    # source.stream() has a retry loop and handles the cleanup latency
    # properly. Letting the stream attempt the open is the right move.
    # Clamp + sanitize
    fps = max(0.1, min(30.0, float(fps) if fps else 1.0))
    w, h = _resolve_resolution(source_id, width, height)
    return StreamingResponse(
        until_shutdown(_mjpeg_stream(src, fps, w, h, motion_overlay=(overlay == "motion"))),
        media_type=f"multipart/x-mixed-replace; boundary={_MJPEG_BOUNDARY.decode().lstrip('-')}",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            # Tell nginx (and any other reverse proxy that honours this
            # header) to NOT buffer the response. Without it, nginx's
            # default 4 KB proxy_buffer holds back frames until the
            # buffer fills or times out — which is what makes 2-second
            # streams take 4 seconds to deliver and fresh streams
            # show black for a beat.
            "X-Accel-Buffering": "no",
            "Connection": "close",
        },
    )


@router.get("/vigilantia/events/{source_id:path}", tags=["Vigilantia"])
async def vision_events_endpoint(source_id: str) -> Any:
    """Server-Sent-Events stream of VLM analysis events for a source.

    Each line is a JSON object emitted by the watcher's continuous-VLM
    path:

        data: {"type":"vlm_analysis","timestamp":"…","description":"…", …}

    The browser opens this with ``new EventSource(...)`` and the
    teleprompter overlay appends each event as it arrives. Stream
    runs until the client disconnects; the watcher itself is
    started/stopped separately via the start/stop endpoints (or via
    the tool plugin's vigilantia_start_watch / vigilantia_stop_watch).
    """
    import json as _json

    from starlette.responses import StreamingResponse

    from ..vision_event_bus import subscribe

    async def _gen() -> Any:
        # Initial comment-line so the EventSource sees a successful
        # 200 and any reverse proxy flushes its first response chunk
        # (some proxies wait for the first byte before forwarding).
        yield b":\n\n"
        async for event in subscribe(source_id):
            payload = _json.dumps(event, ensure_ascii=False)
            yield f"data: {payload}\n\n".encode()

    return StreamingResponse(
        until_shutdown(_gen()),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ============================================================
# Personarium — Identity-Verwaltung
# ============================================================


class FaceSummary(BaseModel):
    """Eine Identity-Zeile fürs Personarium."""
    id: int
    name: str
    embedding_count: int
    last_seen: str
    last_seen_display: str = Field(description="The last sighting as the lists show a moment ('' = never seen)")
    crop_url: str
    notes: str = ""
    address: str = Field(description="How a channel that speaks to the people present addresses this person: by_name, not or as_stranger")
    greeting: str = Field(description="The person's own greeting ('' = the channel's general one)")


class FaceSummaryList(BaseModel):
    faces: list[FaceSummary]


class FaceEvent(BaseModel):
    id: int
    timestamp: str
    source_id: str
    crop_url: str
    confidence: float
    confidence_band: str


class FaceDetailResponse(BaseModel):
    id: int
    name: str
    notes: str
    embedding_count: int
    events: list[FaceEvent]


class FaceRenameRequest(BaseModel):
    name: str = Field(..., min_length=1)


@privacy_router.get("/vigilantia/face/list", response_model=FaceSummaryList, tags=["Vigilantia"])
async def vision_face_list() -> FaceSummaryList:
    """Every person with its picture (the newest crop), how many embeddings it has and when it was seen last."""
    from ..personarium import persons

    return FaceSummaryList(faces=[FaceSummary(**row) for row in await asyncio.to_thread(persons)])


@privacy_router.get(
    "/vigilantia/face/{face_id}/details",
    response_model=FaceDetailResponse,
    tags=["Vigilantia"],
)
async def vision_face_details(face_id: int) -> FaceDetailResponse:
    """Detail-View einer Identity: alle face-Events mit Crops."""
    from ..vision_store import VisionStore
    store = VisionStore()
    face = store.get_face_by_id(face_id)
    if not face:
        raise Missing("no_person", catalog=PLUGIN_DIR, person=face_id)
    events = store.list_face_events(face_id, limit=50)
    emb_count = len(store.list_embeddings(face_id))
    return FaceDetailResponse(
        id=face_id,
        name=str(face["name"]),
        notes=str(face.get("notes") or ""),
        embedding_count=emb_count,
        events=[FaceEvent(**e) for e in events],
    )


@router.post(
    "/vigilantia/face/{face_id}/rename",
    response_model=SystemActionResponse,
    tags=["Vigilantia"],
)
async def vision_face_rename(face_id: int, request: FaceRenameRequest) -> SystemActionResponse:
    """Rename a person (the recognition uses the new name at once); 404 for no such person, 409 for a name another
    person has."""
    from ..personarium import rename

    await asyncio.to_thread(rename, face_id, request.name)
    return SystemActionResponse(success=True, message=f"renamed to '{request.name.strip()}'")


class FaceAddressRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: str = Field(description="by_name (the default), not or as_stranger; any other value is refused with 422")
    greeting: str = Field("", description="The person's own greeting; '' = the channel's general one")


@router.post(
    "/vigilantia/face/{face_id}/address",
    response_model=SystemActionResponse,
    tags=["Vigilantia"],
)
async def vision_face_address(face_id: int, request: FaceAddressRequest) -> SystemActionResponse:
    """How a channel that speaks to the people present (at a door, say) addresses this person, and its own greeting;
    422 for another ``address``, 404 for no such person."""
    from ..personarium import set_address

    await asyncio.to_thread(set_address, face_id, request.address, request.greeting)
    return SystemActionResponse(success=True, message=f"{face_id}: {request.address}")


class StoredVisionData(BaseModel):
    events: int = Field(description="Every stored event")
    persons: list[ChoiceOption] = Field(description="Every person (id as text, name)")


@privacy_router.get("/vigilantia/stored", response_model=StoredVisionData, tags=["Vigilantia"])
async def vision_stored() -> StoredVisionData:
    """What Vigilantia keeps (events, persons) so it can be deleted with the plugin off (data protection): this and
    the deletions below are the plugin's ``privacy`` endpoints, served while it is off too."""
    from ..personarium import persons
    from ..vision_store import VisionStore

    events = await asyncio.to_thread(VisionStore().count_events)
    return StoredVisionData(events=events, persons=[ChoiceOption(id=str(row["id"]), label=str(row["name"]))
                                                   for row in await asyncio.to_thread(persons)])


@privacy_router.delete(
    "/vigilantia/face/{face_id}",
    response_model=SystemActionResponse,
    tags=["Vigilantia"],
)
async def vision_face_delete(face_id: int) -> SystemActionResponse:
    """Delete a person with its embeddings (its events keep no person; the crops stay until the cleanup's
    retention). ``message`` says it in the page's language. 404 for no such person."""
    from .....lib.plugin_base import plugin_text
    from ..personarium import delete

    name, embeddings_deleted = await asyncio.to_thread(delete, face_id)
    log_message(f"👤 Person {face_id} ({name}) deleted with {embeddings_deleted} embeddings")
    return SystemActionResponse(success=True, message=plugin_text(PLUGIN_DIR, "personarium_deleted", name=name, count=embeddings_deleted))


@privacy_router.post("/vigilantia/face/delete", response_model=Deleted, tags=["Vigilantia"])
async def vision_faces_delete_all() -> Deleted:
    """Delete every person with its embeddings, each as ``DELETE /vigilantia/face/{face_id}`` does (data protection: a
    ``privacy`` endpoint, so with the plugin off too)."""
    from ..personarium import delete_all

    deleted = await asyncio.to_thread(delete_all)
    log_message(f"👤 {deleted} persons deleted")
    return Deleted(deleted=deleted)


class FaceEmbedding(BaseModel):
    id: int
    quality: float
    created_at: str
    crop_url: str


@privacy_router.get("/vigilantia/face/{face_id}/embeddings", response_model=list[FaceEmbedding], tags=["Vigilantia"])
async def vision_face_embeddings(face_id: int) -> list[FaceEmbedding]:
    """A person's embeddings, newest first (without the vector); 404 for no such person."""
    from ..personarium import embeddings

    return [FaceEmbedding(**row) for row in await asyncio.to_thread(embeddings, face_id)]


@privacy_router.delete(
    "/vigilantia/face/embedding/{embedding_id}",
    response_model=SystemActionResponse,
    tags=["Vigilantia"],
)
async def vision_embedding_delete(embedding_id: int) -> SystemActionResponse:
    """Delete one embedding (a poor sample: wrong pose, bad light) without the person; 404 for no such one."""
    from ..personarium import delete_embedding

    await asyncio.to_thread(delete_embedding, embedding_id)
    return SystemActionResponse(success=True, message="embedding deleted")


class OpenFace(BaseModel):
    id: int = Field(description="The card: its newest event")
    member_ids: list[int] = Field(description="Every event of the sighting (they share the crop)")
    crop_url: str
    event_type: str = Field(description="face_unsure: the recognition guesses matched_name")
    matched_name: str
    source_name: str
    date_display: str
    time_display: str


class OpenFacesDismiss(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cards: list[int] = Field(min_length=1)


class OpenFaceAssign(BaseModel):
    model_config = ConfigDict(extra="forbid")
    face_id: int | None = Field(None, description="An existing person by id, or:")
    name: str | None = Field(None, description="a person by name, made if new")


class ActionDone(BaseModel):
    message: str = Field(description="What happened, in the page's language")


@privacy_router.get("/vigilantia/face/open", response_model=list[OpenFace], tags=["Vigilantia"])
async def vision_open_faces() -> list[OpenFace]:
    """Every face no person is confirmed for and nobody dismissed, newest first, one card per crop file."""
    from dataclasses import asdict

    from ..personarium import open_faces

    return [OpenFace(**asdict(card)) for card in await asyncio.to_thread(open_faces)]


@router.post("/vigilantia/face/open/dismiss", response_model=ActionDone, tags=["Vigilantia"])
async def vision_open_faces_dismiss(dismissing: OpenFacesDismiss) -> ActionDone:
    """Take cards out of the open faces (their events stay in the Casus); 404 for a card no longer open."""
    from .....lib.plugin_base import plugin_text
    from ..personarium import dismiss

    dismissed = await asyncio.to_thread(dismiss, dismissing.cards)
    return ActionDone(message=plugin_text(PLUGIN_DIR, "personarium_dismissed", count=dismissed))


@router.post("/vigilantia/face/open/{card_id}/assign", response_model=ActionDone, tags=["Vigilantia"])
async def vision_open_face_assign(card_id: int, assigning: OpenFaceAssign) -> ActionDone:
    """Assign the card's face to a person (``face_id``, or ``name`` for an existing or a new one) and learn it from
    the picture (the face model computes the embedding). 404 for a card no longer open, 422 for neither or both of
    ``face_id`` and ``name``, no such person, an empty name, or a face the model no longer finds."""
    from .....lib.prompt_loader import get_language
    from ..personarium import assign

    if (assigning.face_id is None) == (assigning.name is None):
        raise Invalid("person_or_name", catalog=PLUGIN_DIR)
    done = await assign(card_id, face_id=assigning.face_id, name=assigning.name)
    log_message(f"👤 Open face {card_id} → {done.name} ({'learned' if done.learned else 'assigned'})")
    return ActionDone(message=done.message(get_language()))


class RematchState(BaseModel):
    running: bool
    message: str = Field(description="The state or the last outcome in words ('' before the first run)")


def _rematch_state() -> RematchState:
    from .....lib.prompt_loader import get_language
    from ..personarium import rematch

    state = rematch()
    return RematchState(running=state.running, message=state.message(get_language()))


@router.get("/vigilantia/face/rematch", response_model=RematchState, tags=["Vigilantia"])
async def vision_face_rematch_state() -> RematchState:
    return _rematch_state()


@router.post("/vigilantia/face/rematch", response_model=RematchState, status_code=202, tags=["Vigilantia"])
async def vision_face_rematch() -> RematchState:
    """Recognise every open face again against the embeddings: sure matches are assigned (no new embeddings), the
    rest stays open. Answers at once, ``GET`` follows it; 409 while it runs."""
    from ..personarium import start_rematch

    start_rematch()
    return _rematch_state()


@privacy_router.get("/vigilantia/frame", tags=["Vigilantia"])
async def vision_frame(id: int, w: int = 0, zoom: int = 0, thumb: int = 0) -> Response:
    """Gespeichertes Event-Bild als JPEG ausliefern.

    ``id`` ist die Event-ID, ``w`` ein optionaler Ziel-Breiten-Parameter:
    >0 skaliert serverseitig herunter (Casus-Thumbnail nutzt w=80, das
    Bild-Modal lädt ohne ``w`` in Vollauflösung). ``zoom=1`` liefert statt
    des Weitwinkels den Tele-Snap des Events (404, wenn keiner existiert).
    ``thumb=1`` liefert statt des Bildes seine gespeicherte Vorschau (die ein Burst-Ereignis behält, wenn seine
    Einzelbilder gelöscht sind; 404, wenn keine da ist), mit ``zoom=1`` die des Tele-Snaps; kein Ausweichen
    zwischen Bild und Vorschau.
    Kein extra Auth-Gate — es gilt die Login-Cookie-Pflicht der API
    (lib/api/app.py), von außen zusätzlich die Anmeldung am Reverse-Proxy
    (gleiches Niveau wie die face-crop-Auslieferung unter /_upload)."""
    from ..vision_store import VisionStore
    path_str = VisionStore().get_event_frame_path(id, zoom=bool(zoom), thumb=bool(thumb))
    if not path_str:
        raise Missing("event_without_picture", catalog=PLUGIN_DIR, event=id)
    frame_file = Path(path_str)
    if not frame_file.is_file():
        raise Missing("event_picture_gone", catalog=PLUGIN_DIR, event=id)
    data = frame_file.read_bytes()
    if w > 0:
        data = scale_jpeg(data, w)
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


class ZoneMaskPayload(BaseModel):
    """Speicher-Payload des Zonen-Editors."""
    source_id: str
    cols: int = 0
    rows: int = 0
    cells: str = ""          # cols*rows Ziffern aus {0,1,2,3}
    enabled: bool = True     # Schnell-Toggle: aus = Maske bleibt, wirkt nicht


class ZoneMask(BaseModel):
    exists: bool = Field(description="False: the camera has no mask (the other fields are empty)")
    source_id: str
    cols: int = 0
    rows: int = 0
    cells: str = Field(default="", description="cols × rows digits, row by row: 0 nothing, 1 ignore motion, 2 black out, 3 watch only here")
    enabled: bool = Field(default=True, description="Off: the mask stays stored but does not act")


@router.get("/vigilantia/zone-mask", response_model=ZoneMask, tags=["Vigilantia"])
async def get_zone_mask(source_id: str) -> ZoneMask:
    """Gespeicherte Zonen-Maske einer Quelle (für den Editor zum Laden)."""
    entry = (load_vision_settings().get("zone_masks") or {}).get(source_id)
    if not isinstance(entry, dict):
        return ZoneMask(exists=False, source_id=source_id)
    return ZoneMask(exists=True, source_id=source_id, cols=entry.get("cols", 0), rows=entry.get("rows", 0),
                    cells=entry.get("cells", ""), enabled=entry.get("enabled", True))


@router.post(
    "/vigilantia/zone-mask", response_model=SystemActionResponse, tags=["Vigilantia"]
)
async def save_zone_mask(payload: ZoneMaskPayload) -> SystemActionResponse:
    """Zonen-Maske einer Quelle speichern (oder löschen bei mode=off /
    leerem Raster). Schreibt in zone_masks der settings.json von Vigilantia.

    Hinweis: Eine laufende Quelle übernimmt die Maske sofort
    (``reload_zone_mask``); schlägt das fehl, gilt sie beim nächsten Start."""
    painted = any(ch != "0" for ch in payload.cells)
    if painted and (
        payload.cols <= 0
        or payload.rows <= 0
        or len(payload.cells) != payload.cols * payload.rows
        or any(ch not in "0123" for ch in payload.cells)
    ):
        raise BadRequest("zone_grid", catalog=PLUGIN_DIR)

    def apply(data: dict[str, Any]) -> None:
        # Only this camera's entry changes; the other cameras' masks stay as the file holds them right now.
        masks = data.get("zone_masks")
        if not isinstance(masks, dict):
            masks = {}
        if painted:
            masks[payload.source_id] = {
                "cols": payload.cols,
                "rows": payload.rows,
                "cells": payload.cells,
                "enabled": payload.enabled,
            }
        else:
            masks.pop(payload.source_id, None)
        data["zone_masks"] = masks

    update_vision_settings(apply)
    if not painted:
        msg = "zone mask cleared"
    else:
        msg = "zone mask saved" if payload.enabled else "zone mask saved (disabled)"
    # Live in den laufenden Watcher übernehmen — greift sofort, kein
    # Re-Arm/Neustart der Quelle nötig. No-op wenn die Quelle nicht läuft.
    try:
        from ..vision_watcher import get_default_watcher
        get_default_watcher().reload_zone_mask(payload.source_id)
    except (ValueError, sqlite3.Error) as e:  # saved; the watch takes it on its next start
        log_message(f"⚠️ zone mask live-reload failed: {e}")
    return SystemActionResponse(success=True, message=msg)


