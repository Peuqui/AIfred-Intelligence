"""Turns with the camera tools' results, run through the whole LLM pipeline and rendered as a bubble. Run once on the
code before the plugin read its own results (5c-2a), they gave the record ``camera_bubble_before_5c2a.json``; the test
runs them again and compares (the aliases of ``alias`` patched in for ``camera_utils.resolve_source_alias``)."""

from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace
from typing import Any

from aifred.lib.bubble import render_bubble
from aifred.lib.llm_pipeline import run_llm_stream
from aifred.lib.perf_metrics import InferenceWork
from aifred.lib.vision_analyzer import vlm_stats

SID = "a" * 32
CAM = "/_upload/vigilantia/toolcall/" + SID + "/tuer_2026-11-04_14-03-00_000.jpg"
BURST = ["/_upload/vigilantia/toolcall/" + SID + "/f1.jpg", "/_upload/vigilantia/toolcall/" + SID + "/f2.jpg"]
UPLOAD = "/_upload/images/" + SID + "/foto_2026-11-04_14-03-00_000.jpg"
FILM = "/_upload/vigilantia/recordings/cam_door/2026-11-04/a_6s.mp4"
WIDE = "/_upload/vigilantia/films/cam_garden/2026-11-04/c1_140300_wide.mp4"
ZOOM = "/_upload/vigilantia/films/cam_garden/2026-11-04/c1_140300_zoom.mp4"
MOTION = "/_upload/vigilantia/motion/cam_office/2026-11-04/b.jpg"
ALIASES = {"cam_door": "Türkamera", "cam_garden": "Garten"}


def _stats() -> dict[str, Any]:
    return vlm_stats(InferenceWork(prefill_tokens=812, prefill_s=0.5, decode_tokens=40, decode_s=1.0), backend="llamacpp",
                     wall_clock_s=1.5, ttft_s=0.4, load_s=2.25)


def _analysis(**fields: Any) -> str:
    return json.dumps({"success": True, "n_frames": 1, "model": "qwen3-vl", "prompt": "Was siehst du?",
                       "duration_ms": 1500.0, "description": fields["vlm_raw"], "vlm_stats": _stats(), **fields})


# Each scenario: the tool results of one turn (name, result) and the text the model writes after them.
SCENARIOS: dict[str, tuple[list[tuple[str, str]], str]] = {
    "photo": ([("vigilantia_capture", json.dumps({"success": True, "source_id": "cam_door", "source_name": "Türkamera",
                                               "n_frames": 1, "image_urls": [CAM], "image_url": CAM}))],
              f"Hier das Bild. ![Tür]({CAM})"),
    "burst": ([("vigilantia_capture", json.dumps({"success": True, "source_id": "cam_x", "image_url": BURST[-1],
                                               "image_urls": BURST}))], "Zwei Bilder."),
    "recording": ([("vigilantia_capture", json.dumps({"success": True, "source_id": "cam_door", "source_name": "Türkamera",
                                                   "film_url": FILM, "n_frames": 12, "duration_s": 6.0, "fps": 2.0}))],
                  f"Der Film: [Film]({FILM})"),
    "analyze camera": ([("vigilantia_analyze", _analysis(source_id="cam_door", source_name="Türkamera",
                                                      vlm_raw="Eine Tür, davor ein Paket.", image_url=CAM))],
                       "Vor der Tür liegt ein Paket."),
    "photo then analyze": ([
        ("vigilantia_capture", json.dumps({"success": True, "source_id": "cam_door", "image_urls": [CAM], "image_url": CAM})),
        ("vigilantia_analyze", _analysis(source_id="cam_door", vlm_raw="Eine Tür.", image_url=CAM)),
    ], f"Fertig. ![Tür]({CAM})"),
    # Since 5c-2c vigilantia_analyze refuses an upload (the core's describe_image describes it): this scenario stays only as
    # the record of how the bubble of an analysed upload looked, the base test_image_describe compares against.
    "analyze upload": ([("vigilantia_analyze", _analysis(source_id="", source_name="", vlm_raw="Ein Hund im Gras.",
                                                      image_url=UPLOAD))], "Ein Hund."),
    "analyze film": ([("vigilantia_analyze", _analysis(source_id="cam_garden", vlm_raw="Ein Mann geht vorbei.",
                                                    image_url="", film_url=WIDE))], "Ein Mann."),
    "analyze without text": ([("vigilantia_analyze", _analysis(source_id="cam_door", vlm_raw="  ", image_url=CAM))], "Nichts."),
    "query events": ([("vigilantia_query_events", json.dumps({"success": True, "count": 3, "events": [
        {"id": 1, "source_id": "cam_garden", "source_name": "Garten", "timestamp": "2026-11-04T14:03:00",
         "event_type": "person", "image_url": "", "zoom_image_url": "", "film_urls": {"wide": [WIDE], "zoom": [ZOOM]},
         "classification": {"description": "Ein Mann geht zur Tür."}},
        {"id": 2, "source_id": "cam_office", "source_name": "Büro", "timestamp": "2026-11-04T15:00:00",
         "event_type": "motion", "image_url": MOTION, "zoom_image_url": "", "film_urls": {},
         "classification": {"description": "Eine Katze."}},
        {"id": 3, "source_id": "cam_office", "source_name": "", "timestamp": "2026-11-04T16:00:00",
         "event_type": "motion", "image_url": "/_upload/vigilantia/motion/x.jpg", "film_urls": {},
         "classification": {}},
    ], "config_defaults": {"limit": 50}}))],
        f"[Weitwinkel]({WIDE}) [Zoom]({ZOOM}) ![Büro]({MOTION})"),
    "failure": ([("vigilantia_capture", json.dumps({"success": False, "error": "snapshot failed: timeout"}))], "Ging nicht."),
    "other tool with the keys": ([("read_file", json.dumps({"filename": "a.png", "type": "image", "image_url": UPLOAD}))],
                                 "Gelesen."),
}


class _Turn:
    backend_type = "vllm"

    def __init__(self, results: list[tuple[str, str]], answer: str) -> None:
        self._results, self._answer = results, answer

    async def chat_stream(self, model, messages, options, toolkit=None, compression=None, interjections=None):
        yield {"type": "content", "text": "<think>plan</think>Ich schaue nach."}
        for name, result in self._results:
            yield {"type": "tool_call", "name": name, "arguments": "{}"}
            yield {"type": "tool_result", "name": name, "result": result}
        yield {"type": "content", "text": self._answer}
        yield {"type": "done", "metrics": {}}


def bubble_of(name: str) -> dict[str, Any]:
    """Everything a turn leaves: the bubble's markup, the text for the history, the answer, the artifacts, the debug
    lines."""
    results, answer = SCENARIOS[name]

    async def run() -> dict[str, Any]:
        debug: list[str] = []
        async for event in run_llm_stream(
            _Turn(results, answer), "m", [], SimpleNamespace(enable_thinking=False), "AIfred", source="browser",  # type: ignore[arg-type]
        ):
            if event["type"] == "debug":
                debug.append(event["message"])
            if event["type"] == "pipeline_result":
                result = event["result"]
                return {
                    "bubble": render_bubble(result.text, result.artifacts, model_name="AIfred (m)"),
                    "text": result.text, "answer": result.answer_text, "clean": result.text_clean,
                    "artifacts": [{**artifact.to_dict(), "offset": artifact.offset} for artifact in result.artifacts],
                    "debug": debug,
                }
        raise AssertionError("no pipeline result")

    return asyncio.run(run())


def alias(source_id: str, fallback: str = "") -> str:
    """Stand-in for the camera store: the user's aliases of two cameras."""
    return ALIASES.get(source_id, fallback)


_CLOCK = re.compile(r"\d\d\.\d\d\.\s—\s\d\d:\d\d")   # the date and time of a metrics footer


def without_the_time(found: Any) -> Any:
    """``found`` with the time of day of every metrics footer replaced (the record was made at another minute)."""
    if isinstance(found, str):
        return _CLOCK.sub("<time>", found)
    if isinstance(found, list):
        return [without_the_time(item) for item in found]
    if isinstance(found, dict):
        return {key: without_the_time(value) for key, value in found.items()}
    return found
