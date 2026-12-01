"""Bubble artifacts through the whole LLM pipeline: collected where the tools
ran, each camera image once, sub-agent results merged, history references kept."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from aifred.lib.bubble import (
    KIND_COLLAPSIBLE,
    KIND_SANDBOX_HTML,
    KIND_SOURCES,
    KIND_VISION_IMAGES,
    KIND_VLM_OUTPUT,
    render_bubble,
    text_section,
)
from aifred.lib.llm_pipeline import run_llm_stream
from aifred.lib.perf_metrics import InferenceWork
from aifred.lib.sandbox import SANDBOX_HTML_URL_MARKER
from aifred.lib.vision_analyzer import vlm_stats

BURST = ["/_upload/vigilantia/s/f1.jpg", "/_upload/vigilantia/s/f2.jpg"]
PAGE = "/_upload/sandbox_output/s/page.html"


class _Turn:
    """A scripted tool turn: burst snapshot, analyze of its last frame, a
    delegation whose sub-agent built a page and fetched a web page, then the
    answer (which echoes the analysed image and the page marker)."""

    backend_type = "vllm"

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        yield {"type": "content", "text": "<think>plan</think>Ich schaue nach."}
        yield {"type": "tool_call", "name": "vigilantia_capture", "arguments": "{}"}
        yield {"type": "tool_result", "name": "vigilantia_capture", "result": json.dumps({
            "success": True, "source_id": "cam", "image_url": BURST[-1], "image_urls": BURST,
        })}
        yield {"type": "tool_call", "name": "vigilantia_analyze", "arguments": "{}"}
        yield {"type": "tool_result", "name": "vigilantia_analyze", "result": json.dumps({
            "success": True, "source_id": "cam", "image_url": BURST[-1], "vlm_raw": "Eine Tür.",
            "vlm_stats": vlm_stats(InferenceWork(decode_tokens=40, decode_s=1.0), backend="llamacpp",
                                   wall_clock_s=1.5, ttft_s=0.4, load_s=0.0),
            "model": "vlm",
        })}
        yield {"type": "content", "text": "<think>weiter</think>Ich delegiere."}
        yield {"type": "tool_call", "name": "delegate_task", "arguments": "{}"}
        yield {"type": "tool_artifacts", "name": "delegate_task", "artifacts": [
            {"kind": KIND_COLLAPSIBLE, "data": {"title": "Sub-Agent", "sections": [text_section("lief")]}},
            {"kind": KIND_SOURCES, "data": {"urls": [{"url": "https://example.org", "success": True, "tool": "web_fetch"}]}},
            {"kind": KIND_SANDBOX_HTML, "data": {"url": PAGE}},
        ]}
        yield {"type": "tool_result", "name": "delegate_task", "result": f"{SANDBOX_HTML_URL_MARKER}{PAGE}\nBericht"}
        yield {"type": "content", "text": f"Fertig. ![Tür]({BURST[-1]})"}
        yield {"type": "done", "metrics": {}}


def _result():
    async def run():
        async for event in run_llm_stream(
            _Turn(), "m", [], SimpleNamespace(enable_thinking=False), "AIfred", source="browser",  # type: ignore[arg-type]
        ):
            if event["type"] == "pipeline_result":
                return event["result"]
        return None

    result = asyncio.run(run())
    assert result is not None
    return result


def test_artifacts_in_turn_order_each_image_once():
    result = _result()
    kinds = [a.kind for a in result.artifacts]
    # The analysed frame was already shown by the burst: no second image
    # artifact, only the VLM description. The page reported twice (artifact
    # from the sub-agent, marker in its report) appears once.
    assert kinds == [KIND_VISION_IMAGES, KIND_VLM_OUTPUT, KIND_COLLAPSIBLE, KIND_SOURCES, KIND_SANDBOX_HTML]
    assert result.artifacts[0].data["urls"] == BURST
    offsets = [a.offset for a in result.artifacts]
    assert offsets == sorted(offsets)
    assert "\x00" not in result.text


def test_history_text_keeps_one_reference_per_camera_image():
    result = _result()
    # The last frame is referenced once at the top (the model's echo removed);
    # that reference is what later turns can re-examine.
    assert result.text.count(f"]({BURST[-1]})") == 1
    assert result.text.startswith("![")
    assert f"]({BURST[-1]})" in result.text_clean


def test_rendered_bubble_follows_the_turn():
    result = _result()
    html = render_bubble(result.text, result.artifacts, model_name="AIfred (m)")
    markers = ["plan", "Ich schaue nach.", BURST[0], "Eine Tür.", "weiter", "Ich delegiere.",
               "Sub-Agent", "example.org", "page.html", "Fertig."]
    positions = [html.index(m) for m in markers]
    assert positions == sorted(positions)
    # Every frame shown once, although the text references the last one twice
    # over (top reference and the model's own echo).
    assert html.count(BURST[-1]) == 1 and html.count(BURST[0]) == 1


def test_the_answer_is_what_the_model_wrote_after_its_last_tool_call():
    result = _result()
    # The bubble keeps the narration between the tools; history and delivery get the answer alone.
    assert "Ich schaue nach." in result.text and "Ich delegiere." in result.text
    assert "Ich schaue nach." not in result.answer_text and "Ich delegiere." not in result.answer_text
    assert "Fertig." in result.text_clean and "Ich delegiere." not in result.text_clean
    assert f"]({BURST[-1]})" in result.answer_text  # the camera reference for later turns stays
    assert "\x00" not in result.answer_text


class _DraftThenAnswer:
    """The daily-prayer case: the whole message before the tools, and again after them."""

    backend_type = "vllm"

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        yield {"type": "content", "text": "Guten Morgen! Psalm 37."}
        yield {"type": "tool_call", "name": "update_memory", "arguments": "{}"}
        yield {"type": "tool_result", "name": "update_memory", "result": "ok"}
        yield {"type": "content", "text": "Guten Morgen! Psalm 37."}
        yield {"type": "done", "metrics": {}}


def test_a_message_written_before_and_after_the_tools_is_delivered_once():
    async def run():
        async for event in run_llm_stream(
            _DraftThenAnswer(), "m", [], SimpleNamespace(enable_thinking=False), "AIfred", source="scheduler",  # type: ignore[arg-type]
        ):
            if event["type"] == "pipeline_result":
                return event["result"]
        return None

    result = asyncio.run(run())
    assert result is not None
    assert result.text_clean == "Guten Morgen! Psalm 37."
    assert result.text.count("Guten Morgen!") == 2  # the bubble still shows the turn as it ran


FILM_WIDE = "/_upload/vigilantia/films/cam/2026-11-04/c1_140300_wide.mp4"
FILM_ZOOM = "/_upload/vigilantia/films/cam/2026-11-04/c1_140300_zoom.mp4"


class _BurstEventShown:
    """vigilantia_query_events returns a burst happening (no picture, two films) next to a single-picture one; the model
    links both films and embeds the other happening's picture."""

    backend_type = "vllm"

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        yield {"type": "tool_call", "name": "vigilantia_query_events", "arguments": "{}"}
        yield {"type": "tool_result", "name": "vigilantia_query_events", "result": json.dumps({
            "success": True, "count": 2, "events": [
                {"id": 1, "source_name": "Garten", "timestamp": "2026-11-04T14:03:00", "image_url": "",
                 "zoom_image_url": "", "film_urls": {"wide": [FILM_WIDE], "zoom": [FILM_ZOOM]},
                 "classification": {"description": "Ein Mann geht zur Tür."}},
                {"id": 2, "source_name": "Büro", "timestamp": "2026-11-04T15:00:00", "image_url": BURST[0],
                 "zoom_image_url": "", "film_urls": {}, "classification": {"description": "Eine Katze."}},
            ],
        })}
        yield {"type": "content", "text": f"[Weitwinkel]({FILM_WIDE}) [Zoom]({FILM_ZOOM}) ![Büro]({BURST[0]})"}
        yield {"type": "done", "metrics": {}}


def test_the_description_of_a_burst_event_hangs_on_the_film_shown():
    async def run():
        async for event in run_llm_stream(
            _BurstEventShown(), "m", [], SimpleNamespace(enable_thinking=False), "AIfred", source="browser",  # type: ignore[arg-type]
        ):
            if event["type"] == "pipeline_result":
                return event["result"]
        return None

    result = asyncio.run(run())
    assert result is not None
    block = result.text[: result.text.index("</image_descriptions>")]
    assert block.count("Ein Mann geht zur Tür.") == 1        # both films carry it: shown once
    assert "Garten · 14:03" in block and "Eine Katze." in block and "Büro · 15:00" in block


class _PlaybackStarted:
    """A tool that answered by acting: its result carries the core's protocol key ``SILENT_REPLY``."""

    backend_type = "vllm"

    def __init__(self, flag: object) -> None:
        self._flag = flag

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        from aifred.lib.function_calling import SILENT_REPLY

        yield {"type": "tool_call", "name": "any_tool", "arguments": "{}"}
        yield {"type": "tool_result", "name": "any_tool", "result": json.dumps({"success": True, SILENT_REPLY: self._flag})}
        yield {"type": "content", "text": "Läuft."}
        yield {"type": "done", "metrics": {}}


def test_a_tool_that_answered_by_acting_silences_the_reply_whoever_it_is():
    """``function_calling.SILENT_REPLY``: the one key of a tool's result the core reads (besides the error form), from
    any tool; only ``true`` counts."""
    def silent(flag: object) -> bool:
        async def run():
            async for event in run_llm_stream(
                _PlaybackStarted(flag), "m", [], SimpleNamespace(enable_thinking=False), "AIfred", source="browser",  # type: ignore[arg-type]
            ):
                if event["type"] == "pipeline_result":
                    return event["result"].silent_reply
            return None

        return bool(asyncio.run(run()))

    assert silent(True) is True
    assert silent("true") is False and silent(False) is False
