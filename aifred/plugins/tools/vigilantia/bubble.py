"""What the camera tools' results add to the turn's bubble (``VigilantiaPlugin.tool_bubble``): the pictures and films they
took or analysed, the VLM's description with its metrics footer, and the VLM descriptions of queried events for the
pictures and films the answer shows. Moved unchanged from the core's LLM pipeline (5c-2a): of a tool's result the core
reads only its own protocol (``function_calling.SILENT_REPLY``, the error form), none of the camera tools' keys."""

from __future__ import annotations

import json
from typing import Any

from ....lib import camera_utils
from ....lib.bubble import (
    KIND_VISION_FILM,
    KIND_VISION_IMAGES,
    BubbleArtifact,
    ToolBubble,
)
from ....lib.image_describe import add_description


def _source_alias(source_id: Any) -> str:
    return str(camera_utils.resolve_source_alias(str(source_id), fallback="Snapshot"))


def _event_descriptions(query_result: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """URL → (label, VLM description) for the events of a ``vigilantia_query_events`` result. A single-picture event is
    keyed by its ``image_url``; a burst event has no picture any more, only films (``film_urls`` by lens), so its
    description hangs on each film URL."""
    described: dict[str, tuple[str, str]] = {}
    for ev in (query_result.get("events") or []):
        if not isinstance(ev, dict):
            continue
        desc = str((ev.get("classification") or {}).get("description") or "").strip()
        if not desc:
            continue
        film_urls = [str(url) for urls in (ev.get("film_urls") or {}).values() for url in urls]
        name = str(ev.get("source_name") or ev.get("source_id") or "")
        ts = str(ev.get("timestamp") or "")
        tlabel = ts[11:16] if len(ts) >= 16 else ts
        label = " · ".join(p for p in (name, tlabel) if p)
        for url in (str(ev.get("image_url") or "").strip(), *film_urls):
            if url:
                described[url] = (label, desc)
    return described


def _analysis(result_text: str, bubble: ToolBubble) -> None:
    """vigilantia_analyze: the analysed picture (if any) and the VLM's description of it, shown like the core's describer
    shows its own (``image_describe.add_description``); the picture's label is the camera alias (e.g. "Türkamera")."""
    try:
        parsed = json.loads(result_text)
    except ValueError:
        return
    if isinstance(parsed, dict):
        add_description(bubble, parsed, _source_alias(parsed.get("source_id", "")))


def tool_bubble(result_text: str) -> ToolBubble:
    """What one result of a camera tool adds to the bubble (each part only where the result carries it)."""
    bubble = ToolBubble()
    if result_text and "vlm_raw" in result_text:
        _analysis(result_text, bubble)

    # vigilantia_capture (a photo, no VLM) returns image_url without vlm_raw, and for a burst all frames in image_urls —
    # all of them are shown.
    if result_text and '"image_url"' in result_text and '"vlm_raw"' not in result_text:
        try:
            parsed = json.loads(result_text)
            if isinstance(parsed, dict) and parsed.get("image_url") and parsed.get("source_id"):
                frames = [str(u) for u in (parsed.get("image_urls") or [parsed["image_url"]])]
                bubble.artifacts.append(BubbleArtifact(
                    KIND_VISION_IMAGES,
                    {"urls": frames, "alt": _source_alias(parsed.get("source_id"))},
                ))
        except (ValueError, json.JSONDecodeError):
            pass

    # vigilantia_capture with duration_s (and vigilantia_analyze of a film): the film plays in the bubble.
    if result_text and '"film_url"' in result_text:
        try:
            parsed = json.loads(result_text)
            if isinstance(parsed, dict) and parsed.get("film_url"):
                bubble.artifacts.append(BubbleArtifact(
                    KIND_VISION_FILM,
                    {"url": str(parsed["film_url"]), "label": _source_alias(parsed.get("source_id"))},
                ))
        except (ValueError, json.JSONDecodeError):
            pass

    # vigilantia_query_events: the VLM description of each event, for the core to hang over the pictures and films the
    # answer shows (URL → (label, description)). A burst event has no picture any more, only films (film_urls by
    # lens): its description hangs on each of them.
    if result_text and '"events"' in result_text and '"image_url"' in result_text:
        try:
            bubble.image_descriptions.update(_event_descriptions(json.loads(result_text)))
        except (ValueError, json.JSONDecodeError):
            pass
    return bubble
