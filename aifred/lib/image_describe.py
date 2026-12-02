"""``describe_image``: the core's tool that has the pictures of a conversation described (Peuqui 01.12.2026).

What the conversation holds itself (an upload of the user, a picture a file tool prepared, a screenshot or plot a
tool made) is described here, with every plugin off too. Who describes is the Regel A of ``vision_routing``
(``image_describer``), the one rule for pictures as text. A plugin that has pictures of its own (a camera) describes
them with its own tool; this tool reaches only the core's folders of the session (``vision_utils.conversation_file_path``,
VI7), never a plugin's folder.

The describing itself (``requested_urls``, ``question``, ``read_picture``, ``describe_pictures``) and the bubble (the
described picture and the image model's text with its metrics footer, ``add_description``) are shared with a plugin's
own describing tool, which adds only what is its own (its folders, its rule, a film, its log).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .bubble import KIND_VISION_IMAGES, KIND_VLM_OUTPUT, BubbleArtifact, ToolBubble
from .config import PROJECT_ROOT, VISION_DESCRIBE_MAX_FRAMES
from .function_calling import Tool
from .plugin_base import PluginContext, load_tool_description, load_tool_parameters
from .security import TIER_READONLY

if TYPE_CHECKING:
    from .frame import Frame
    from .vision_routing import Describer

TOOL_NAME = "describe_image"
TOOL_TIER = TIER_READONLY


def _err(message: str) -> str:
    return json.dumps({"success": False, "error": message})


class NotDescribed(Exception):
    """Why nothing was described, said to the model; a describing tool returns it as its error."""


def requested_urls(image_urls: Any) -> list[str]:
    """The URLs a describing tool was given: one or a list (a list is described as one sequence); [] for none."""
    if isinstance(image_urls, str):
        return [image_urls] if image_urls else []
    if isinstance(image_urls, list):
        return [str(url) for url in image_urls if url]
    return []


def question(prompt: str | None) -> str:
    """The caller's question to the image model, else the general one (the same as for pictures in the chat)."""
    from .prompt_loader import load_prompt

    return prompt or load_prompt("vision/default_question")


async def read_picture(path: Path, url: str, source_id: str = "") -> Frame:
    """The picture behind ``url`` (resolved to ``path`` by the caller's own folders) as a frame, read off the event
    loop (a picture can be several MB).

    Raises:
        NotDescribed: the file cannot be read."""
    from .frame import Frame

    try:
        data = await asyncio.to_thread(path.read_bytes)
    except OSError as e:
        raise NotDescribed(f"cannot read image {url}: {e}") from e
    return Frame(source_id=source_id, timestamp=datetime.now(), image_bytes=data)


async def describe_pictures(
    frames: list[Frame], prompt: str, pick: Callable[[], Describer], *, what: str, tool: str,
) -> dict[str, Any]:
    """Have ``frames`` described by the describer ``pick`` chooses (the caller's rule of ``vision_routing``), at full
    resolution: a deliberate look by the agent inside its turn (small text, OCR). The result's fields, as the bubble
    reads them (``add_description``: ``vlm_raw``, ``vlm_stats``, ``model``).

    Raises:
        NotDescribed: no describer, a failed call, or no text even after the describer's own retry (a transient glitch
        under memory pressure): an honest error, never a silent empty description (``what`` names the pictures,
        ``tool`` the tool to call again)."""
    from .vision_analyzer import analyze_sequence
    from .vision_routing import NoVisionModelError, describe_via

    try:
        result = await describe_via(
            pick,
            lambda describer: analyze_sequence(
                frames, prompt, while_held="wait", model=describer.model, max_pixels=0,
            ),
        )
    except NoVisionModelError as e:
        raise NotDescribed(f"no vision model available: {e}") from e
    except RuntimeError as e:
        raise NotDescribed(f"VLM call failed: {e}") from e
    if not result.text.strip():
        raise NotDescribed(
            f"VLM returned no description for {what} — likely a transient overload. Try {tool} again for this "
            f"image; if it keeps failing, report it to the user."
        )
    return {
        "n_frames": result.n_frames,
        "model": result.model,
        "prompt": result.prompt,
        "duration_ms": round(result.duration_ms, 1),
        "description": result.text,
        "vlm_raw": result.text,
        "vlm_stats": result.metadata["stats"],   # always set by vision_analyzer: the footer's one source
    }


def describe_image_status(tool_name: str, tool_args: dict[str, Any], lang: str) -> str:
    """The status line shown while the tool runs; "" for any other tool."""
    from .i18n import t

    return t(f"tool_{TOOL_NAME}", lang=lang) if tool_name == TOOL_NAME else ""


def describe_image_tools(ctx: PluginContext) -> list[Tool]:
    """The tool for ``ctx``, in every source (e-mail, schedule and webhook too; Peuqui 01.12.2026): it reaches only the
    pictures of its own session, which the same sender brought in, and what the image model makes of them is text
    like the message itself, so an unverified sender gains nothing by it."""
    return [_describe_image_tool(ctx)]


def _describe_image_tool(ctx: PluginContext) -> Tool:
    async def _describe(image_urls: Any, prompt: str | None = None) -> str:
        from .config import get_effective_model_from_settings
        from .vision_routing import image_describer
        from .vision_utils import conversation_file_path, get_image_url, is_image_file

        urls = requested_urls(image_urls)
        if not urls:
            return _err("image_urls required — pass the image_url(s) of pictures in this conversation.")
        frames: list[Frame] = []
        paths: list[Path] = []
        try:
            for url in urls[:VISION_DESCRIBE_MAX_FRAMES]:
                path = conversation_file_path(url, ctx.session_id)
                if path is None or not path.is_file():
                    return _err(
                        f"image not found in this conversation: {url} — pass the image_url of a picture of this "
                        f"conversation (an upload, a picture a file tool prepared, a screenshot a tool made) exactly as it "
                        f"stands there, under /_upload/."
                    )
                if not is_image_file(path):
                    return _err(f"{url} is no picture (a film, a document …); describe_image describes pictures only.")
                frames.append(await read_picture(path, url))
                paths.append(path)
            fields = await describe_pictures(
                frames, question(prompt), lambda: image_describer(get_effective_model_from_settings(ctx.agent_id)),
                what="the image", tool=TOOL_NAME,
            )
        except NotDescribed as refusal:
            return _err(str(refusal))
        # The URL derived from the resolved file, not the model's spelling of it (a missing leading slash would
        # render as a broken relative link in the bubble).
        return json.dumps({"success": True, **fields, "image_url": get_image_url(paths[-1])})

    return Tool(
        name=TOOL_NAME,
        description=load_tool_description(PROJECT_ROOT, TOOL_NAME),
        parameters=load_tool_parameters(PROJECT_ROOT, TOOL_NAME),
        executor=_describe,
        tier=TOOL_TIER,
        observes=True,  # a fresh look each call (function_calling.Tool.observes)
        checks_work=True,  # a reviewer keeps it (function_calling.Tool.checks_work)
    )


def tool_bubble(result_text: str) -> ToolBubble:
    """What a result of ``describe_image`` adds to the bubble: the picture, labelled with its file name, and the
    description."""
    bubble = ToolBubble()
    try:
        parsed = json.loads(result_text)
    except ValueError:
        return bubble
    if isinstance(parsed, dict):
        add_description(bubble, parsed, Path(str(parsed.get("image_url") or "")).name)
    return bubble


def add_description(bubble: ToolBubble, result: dict[str, Any], alt: str) -> None:
    """The described picture (when ``result`` names one in ``image_url``, labelled ``alt``), then the image model's
    text (``vlm_raw``) as a ``<vlm_output>`` collapsible with a metrics footer like the chat model's, and the metrics
    line for the debug console. The tool puts the text under ``vlm_raw`` so the system, not the model's formatting,
    decides how it is shown. Nothing for a result without text (an error)."""
    from .formatting import build_inference_metadata
    from .model_discovery import running_profile_label
    from .perf_metrics import InferenceWork

    text = result.get("vlm_raw", "")
    if not isinstance(text, str) or not text.strip():
        return
    stats = result.get("vlm_stats") or {}
    model = result.get("model", "")
    work = InferenceWork.from_dict(stats["work"])
    _, footer, debug_line = build_inference_metadata(
        ttft=stats.get("ttft_s"),
        inference_time=float(stats["inference_s"]),
        work=work,
        source=f"VL ({running_profile_label(model)})" if model else "VL",
        tokens_prompt=work.prefill_tokens,
        backend_type=str(stats["backend"]),
        agent_label="👁️ VLM",
        load_time=float(stats.get("load_s") or 0.0),
    )
    body = text.strip()
    if footer:
        body += f"\n\n{footer}"
    image_url = result.get("image_url", "")
    if isinstance(image_url, str) and image_url:
        bubble.artifacts.append(BubbleArtifact(KIND_VISION_IMAGES, {"urls": [image_url], "alt": alt}))
    bubble.artifacts.append(BubbleArtifact(KIND_VLM_OUTPUT, {"body": body}))
    if debug_line:
        bubble.debug_lines.append(debug_line)
