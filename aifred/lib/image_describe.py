"""``describe_image``: the core's tool that has the pictures of a conversation described (Peuqui 01.12.2026).

What the conversation holds itself (an upload of the user, a picture ``read_file`` prepared, a sandbox screenshot or
plot) is described here, with every plugin off too. Who describes is the Regel A of ``vision_routing``
(``image_describer``), the one rule for pictures as text. A plugin that has pictures of its own (a camera) describes
them with its own tool; this tool reaches only the core's folders of the session (``vision_utils.conversation_file_path``,
VI7), never a plugin's folder.

The bubble shows the described picture and the image model's text with its metrics footer (``add_description``);
a plugin's own describing tool shows its result the same way through it.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .bubble import KIND_VISION_IMAGES, KIND_VLM_OUTPUT, BubbleArtifact, ToolBubble
from .config import PROJECT_ROOT, VISION_DESCRIBE_MAX_FRAMES
from .function_calling import Tool
from .plugin_base import PluginContext, load_tool_description, load_tool_parameters
from .security import TIER_READONLY, senders_verified

TOOL_NAME = "describe_image"
TOOL_TIER = TIER_READONLY


def _err(message: str) -> str:
    return json.dumps({"success": False, "error": message})


def describe_image_tools(ctx: PluginContext) -> list[Tool]:
    """The tool for ``ctx``: only where every sender is verified (``security.senders_verified``), as the describing
    tool was offered before the split from the camera's (5c-2c)."""
    return [_describe_image_tool(ctx)] if senders_verified(ctx.source) else []


def _describe_image_tool(ctx: PluginContext) -> Tool:
    async def _describe(image_urls: Any, prompt: str | None = None) -> str:
        from .config import get_effective_model_from_settings
        from .frame import Frame
        from .prompt_loader import load_prompt
        from .vision_analyzer import analyze_sequence
        from .vision_routing import NoVisionModelError, describe_via, image_describer
        from .vision_utils import conversation_file_path, get_image_url, is_video_file

        # A single url or a list; a list is sent as one sequence.
        if isinstance(image_urls, str):
            urls = [image_urls]
        elif isinstance(image_urls, list):
            urls = [str(url) for url in image_urls if url]
        else:
            urls = []
        if not urls:
            return _err("image_urls required — pass the image_url(s) of pictures in this conversation.")

        frames: list[Frame] = []
        paths: list[Path] = []
        for url in urls[:VISION_DESCRIBE_MAX_FRAMES]:
            path = conversation_file_path(url, ctx.session_id)
            if path is None or not path.is_file():
                return _err(
                    f"image not found in this conversation: {url} — pass the image_url of a picture of this "
                    f"conversation (an upload, a picture read_file prepared, a sandbox screenshot) exactly as it "
                    f"stands there, under /_upload/."
                )
            if is_video_file(path):
                return _err(f"{url} is a film; describe_image describes pictures only.")
            try:
                # Off the event loop: a picture can be several MB.
                data = await asyncio.to_thread(path.read_bytes)
            except OSError as e:
                return _err(f"cannot read image {url}: {e}")
            frames.append(Frame(source_id="", timestamp=datetime.now(), image_bytes=data))
            paths.append(path)

        actual_prompt = prompt or load_prompt("vision/default_question")
        try:
            result = await describe_via(
                lambda: image_describer(get_effective_model_from_settings(ctx.agent_id)),
                lambda describer: analyze_sequence(
                    frames,
                    actual_prompt,
                    while_held="wait",  # the agent's own tool call inside a turn
                    model=describer.model,
                    # A deliberate look: full resolution (small text, OCR), not the downscaled default.
                    max_pixels=0,
                ),
            )
        except NoVisionModelError as e:
            return _err(f"no vision model available: {e}")
        except RuntimeError as e:
            return _err(f"VLM call failed: {e}")

        # No text even after analyze_sequence's own retry (a transient glitch under memory pressure): an honest error,
        # never a silent empty description.
        if not result.text.strip():
            return _err(
                "VLM returned no description for the image — likely a transient overload. Try describe_image again; "
                "if it keeps failing, report it to the user."
            )
        return json.dumps({
            "success": True,
            "n_frames": result.n_frames,
            "model": result.model,
            "prompt": result.prompt,
            "duration_ms": round(result.duration_ms, 1),
            "description": result.text,
            # vlm_raw and vlm_stats are for the bubble (add_description); vlm_stats is always set by vision_analyzer.
            "vlm_raw": result.text,
            "vlm_stats": result.metadata["stats"],
            # The URL derived from the resolved file, not the model's spelling of it (a missing leading slash would
            # render as a broken relative link in the bubble).
            "image_url": get_image_url(paths[-1]),
        })

    return Tool(
        name=TOOL_NAME,
        description=load_tool_description(PROJECT_ROOT, TOOL_NAME),
        parameters=load_tool_parameters(PROJECT_ROOT, TOOL_NAME),
        executor=_describe,
        tier=TOOL_TIER,
        observes=True,  # a fresh look each call (function_calling.Tool.observes)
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
