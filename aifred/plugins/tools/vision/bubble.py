"""What the camera tools' results add to the turn's bubble (``VisionPlugin.tool_bubble``): the pictures and films they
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
    KIND_VLM_OUTPUT,
    BubbleArtifact,
    ToolBubble,
)
from ....lib.formatting import build_inference_metadata
from ....lib.model_discovery import running_profile_label
from ....lib.perf_metrics import InferenceWork


def _source_alias(source_id: Any) -> str:
    return str(camera_utils.resolve_source_alias(str(source_id), fallback="Snapshot"))


def _event_descriptions(query_result: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """URL → (label, VLM description) for the events of a ``vision_query_events`` result. A single-picture event is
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
    """vision_analyze: the analysed image (if any), then the VLM's description of it as a ``<vlm_output>``
    collapsible with a metrics footer like the chat LLM's, and the metrics line for the debug console. The tool puts
    the description under "vlm_raw" so the system, not the model's text formatting, decides how it is shown."""
    try:
        parsed = json.loads(result_text)
        if isinstance(parsed, dict):
            vlm_text = parsed.get("vlm_raw", "")
            vlm_stats = parsed.get("vlm_stats", {}) or {}
            vlm_model = parsed.get("model", "")
            image_url = parsed.get("image_url", "")
            vlm_source_id = parsed.get("source_id", "")
            if isinstance(vlm_text, str) and vlm_text.strip():
                # Reuse build_inference_metadata so the VLM bubble footer + debug console line look identical to the
                # chat-LLM ones (locale-aware number formatting included).
                vlm_work = InferenceWork.from_dict(vlm_stats["work"])
                _, vlm_meta_display, vlm_debug_msg = build_inference_metadata(
                    ttft=vlm_stats.get("ttft_s"),
                    inference_time=float(vlm_stats["inference_s"]),
                    work=vlm_work,
                    source=f"VL ({running_profile_label(vlm_model)})" if vlm_model else "VL",
                    tokens_prompt=vlm_work.prefill_tokens,
                    backend_type=str(vlm_stats["backend"]),
                    agent_label="👁️ VLM",
                    load_time=float(vlm_stats.get("load_s") or 0.0),
                )
                body = vlm_text.strip()
                if vlm_meta_display:
                    body += f"\n\n{vlm_meta_display}"
                # The analysed image (if not shown yet this turn), then the VLM's description of it. Alt text is the
                # user-given camera alias (e.g. "Türkamera").
                if isinstance(image_url, str) and image_url:
                    bubble.artifacts.append(BubbleArtifact(
                        KIND_VISION_IMAGES,
                        {"urls": [image_url], "alt": _source_alias(vlm_source_id)},
                    ))
                bubble.artifacts.append(BubbleArtifact(KIND_VLM_OUTPUT, {"body": body}))
                if vlm_debug_msg:
                    bubble.debug_lines.append(vlm_debug_msg)
    except (ValueError, json.JSONDecodeError):
        pass


def tool_bubble(result_text: str) -> ToolBubble:
    """What one result of a camera tool adds to the bubble (each part only where the result carries it)."""
    bubble = ToolBubble()
    if result_text and "vlm_raw" in result_text:
        _analysis(result_text, bubble)

    # vision_capture (a photo, no VLM) returns image_url without vlm_raw, and for a burst all frames in image_urls —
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

    # vision_capture with duration_s (and vision_analyze of a film): the film plays in the bubble.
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

    # vision_query_events: the VLM description of each event, for the core to hang over the pictures and films the
    # answer shows (URL → (label, description)). A burst event has no picture any more, only films (film_urls by
    # lens): its description hangs on each of them.
    if result_text and '"events"' in result_text and '"image_url"' in result_text:
        try:
            bubble.image_descriptions.update(_event_descriptions(json.loads(result_text)))
        except (ValueError, json.JSONDecodeError):
            pass
    return bubble
